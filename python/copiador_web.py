#!/usr/bin/env python3
"""
Copiador SD con interfaz web local (macOS y Windows, sin instalar nada extra).

Ejecuta este archivo (doble clic en "Copiador SD (Mac).command" o
"Copiador SD (Windows).bat") y se abrirá el navegador con el copiador.

- Detecta sola la tarjeta (carpeta DCIM/Camera01).
- Filtra por rango de fechas y por tipo, o marca archivo por archivo.
- Copia uno por uno, en bloques grandes (lo más rápido para una SD).
- Barra de progreso, gráfica de velocidad, tiempo restante y checklist.
- Si se interrumpe, vuelve a abrirlo: lo ya copiado se salta solo.
- Solo escucha en 127.0.0.1 (tu propia computadora).
"""
import errno
import hashlib
import glob
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ES_WINDOWS = os.name == "nt"
ES_MAC = sys.platform == "darwin"
BLOQUE = 16 * 1024 * 1024
BLOQUE_MIN = 512 * 1024
REINTENTOS = 3
CHECKLIST = "copiados_checklist.txt"
CARPETA_SCRIPT = Path(__file__).resolve().parent
TOKEN = secrets.token_urlsafe(16)

TIPOS = {".insp": "foto", ".jpg": "foto", ".jpeg": "foto", ".dng": "raw",
         ".insv": "video", ".mp4": "video", ".mov": "video", ".lrv": "preview"}


# ----------------------------------------------------------------- utilidades
def buscar_sd():
    if ES_WINDOWS:
        cands = [f"{l}:\\DCIM\\Camera01" for l in "DEFGHIJKLMNOPQRSTUVWXYZ"]
    else:
        cands = glob.glob("/Volumes/*/DCIM/Camera01")
    return [c for c in cands if os.path.isdir(c)]


def espacio_libre(ruta):
    p = Path(ruta)
    while not p.exists() and p.parent != p:
        p = p.parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return 0


def leer_checklist(destino):
    try:
        with open(Path(destino) / CHECKLIST, encoding="utf-8", errors="ignore") as f:
            return {ln[4:].split("\t")[0].strip() for ln in f if ln.startswith("OK  ")}
    except OSError:
        return set()


def leer_fallidos(destino):
    """Archivos cuyo último resultado en el checklist fue un error: {nombre: motivo}."""
    fallidos = {}
    try:
        with open(Path(destino) / CHECKLIST, encoding="utf-8", errors="ignore") as f:
            for ln in f:
                partes = ln[4:].rstrip("\r\n").split("\t")
                if ln.startswith("OK  "):
                    fallidos.pop(partes[0].strip(), None)
                elif ln.startswith("ERR "):
                    fallidos[partes[0].strip()] = partes[2] if len(partes) > 2 else "error al copiar"
    except OSError:
        pass
    return fallidos


def carpeta_legible(ruta):
    try:
        with os.scandir(ruta) as it:
            next(it, None)
        return True
    except OSError:
        return False


def listar(origen, destino):
    origen, destino = Path(origen), Path(destino)
    if not origen.is_dir():
        raise ValueError(f"No encuentro la carpeta {origen}")
    previos = leer_checklist(destino)
    fallidos = leer_fallidos(destino)
    archivos = []
    with os.scandir(origen) as it:
        for e in it:
            if not e.is_file() or e.name.startswith(".") or e.name.endswith(".part"):
                continue
            st = e.stat()
            m = re.search(r"_(\d{8})_(\d{6})", e.name)
            try:
                dt = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
            except (AttributeError, ValueError):
                dt = datetime.fromtimestamp(st.st_mtime)
            d = destino / e.name
            estado = ""
            try:
                if d.stat().st_size == st.st_size:
                    estado = "dest"
            except OSError:
                if e.name in previos:
                    estado = "check"
            archivos.append({
                "n": e.name, "s": st.st_size,
                "f": dt.strftime("%Y-%m-%d"), "h": dt.strftime("%H:%M"),
                "t": TIPOS.get(Path(e.name).suffix.lower(), "otro"), "d": estado,
                "e": "" if estado == "dest" else fallidos.get(e.name, "")})
    archivos.sort(key=lambda a: (a["f"], a["h"], a["n"]))
    return archivos


def elegir_carpeta(inicial):
    """Abre el diálogo nativo para elegir carpeta. Devuelve la ruta o None."""
    try:
        if ES_MAC:
            def esc(s):
                return s.replace("\\", "\\\\").replace('"', '\\"')
            base = 'POSIX path of (choose folder with prompt "Elige una carpeta"'
            if inicial and os.path.isdir(inicial):
                base += f' default location (POSIX file "{esc(inicial)}")'
            r = subprocess.run(["osascript", "-e", base + ")"],
                               capture_output=True, text=True)
            return r.stdout.strip() or None
        codigo = ("import sys,tkinter as tk;from tkinter import filedialog as f;"
                  "r=tk.Tk();r.withdraw();r.attributes('-topmost',True);"
                  "print(f.askdirectory(initialdir=sys.argv[1],title='Elige una carpeta') or '')")
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        r = subprocess.run([sys.executable, "-c", codigo, inicial or str(Path.home())],
                           capture_output=True, text=True, encoding="utf-8", env=env)
        return str(Path(r.stdout.strip())) if r.stdout.strip() else None
    except Exception:
        return None


def abrir_carpeta(ruta):
    if ES_WINDOWS:
        os.startfile(ruta)  # noqa
    elif ES_MAC:
        subprocess.Popen(["open", ruta])
    else:
        subprocess.Popen(["xdg-open", ruta])


class Despierto:
    """Evita que la computadora se duerma mientras copia."""
    def __enter__(self):
        self.proc = None
        try:
            if ES_WINDOWS:
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
            elif ES_MAC:
                self.proc = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
        except Exception:
            pass
        return self

    def __exit__(self, *a):
        try:
            if ES_WINDOWS:
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
            elif self.proc:
                self.proc.terminate()
        except Exception:
            pass


# ------------------------------------------------------------------- copiado
class Cancelado(Exception):
    pass


LOCK = threading.Lock()
CANCELAR = threading.Event()
PROG = {"activo": False, "terminado": False}


def copiar_archivo(src, dst, size, al_avanzar):
    tmp = dst.with_name(dst.name + ".part")
    copiado = 0
    try:
        with open(src, "rb", buffering=0) as fi, open(tmp, "wb") as fo:
            buf = bytearray(BLOQUE)
            vista = memoryview(buf)
            # Bloque adaptable: pequeño si la tarjeta es lenta (avance fluido),
            # grande si es rápida.
            bloque = BLOQUE_MIN
            while True:
                if CANCELAR.is_set():
                    raise Cancelado()
                t = time.perf_counter()
                k = fi.readinto(vista[:bloque])
                if not k:
                    break
                fo.write(vista[:k])
                copiado += k
                al_avanzar(copiado)
                dt = time.perf_counter() - t
                if dt < 0.1:
                    bloque = min(bloque * 2, BLOQUE)
                elif dt > 0.4:
                    bloque = max(bloque // 2, BLOQUE_MIN)
            fo.flush()
            os.fsync(fo.fileno())
        if copiado != size:
            raise OSError(f"tamaño incorrecto ({copiado} de {size} bytes)")
        shutil.copystat(src, tmp)
        os.replace(tmp, dst)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def md5(ruta):
    h = hashlib.md5()
    with open(ruta, "rb") as f:
        while b := f.read(BLOQUE):
            if CANCELAR.is_set():
                raise Cancelado()
            h.update(b)
    return h.hexdigest()


def trabajo(origen, destino, nombres, verificar, omitir):
    origen, destino = Path(origen), Path(destino)
    P = PROG
    try:
        destino.mkdir(parents=True, exist_ok=True)
        # Los que fallaron antes van al final, para no frenar a los demás.
        antes = leer_fallidos(destino)
        nombres = sorted(nombres, key=lambda n: n in antes)
        intentos = 1 if omitir else REINTENTOS
        tam = {}
        for n in nombres:
            try:
                tam[n] = (origen / n).stat().st_size
            except OSError:
                tam[n] = 0
        with LOCK:
            P.update(total=sum(tam.values()), hechos=0, saltado_bytes=0, t0=None,
                     inicio=time.time(), fin=None)

        with Despierto(), open(destino / CHECKLIST, "a", encoding="utf-8") as flog:
            flog.write(f"\n=== Sesión {datetime.now():%Y-%m-%d %H:%M:%S} ===\n")
            for i, n in enumerate(nombres, 1):
                if CANCELAR.is_set():
                    break
                src, dst, size = origen / n, destino / n, tam[n]
                with LOCK:
                    P.update(i=i, actual=n, a_tam=size, a_hechos=0)
                    P["estados"][n] = "copiando"

                try:
                    ya = dst.exists() and dst.stat().st_size == size and size > 0
                except OSError:
                    ya = False
                if ya:
                    with LOCK:
                        P["hechos"] += size
                        P["saltado_bytes"] += size
                        P["estados"][n] = "saltado"
                        P["saltados"] += 1
                    continue

                with LOCK:
                    if P["t0"] is None:
                        P["t0"] = time.time()

                def avance(b):
                    with LOCK:
                        P["a_hechos"] = b

                for intento in range(1, intentos + 1):
                    try:
                        copiar_archivo(src, dst, size, avance)
                        if verificar:
                            with LOCK:
                                P["estados"][n] = "verificando"
                            if md5(src) != md5(dst):
                                dst.unlink()
                                raise OSError("la verificación MD5 no coincide")
                        flog.write(f"OK  {n}\t{size}\n")
                        flog.flush()
                        with LOCK:
                            P["hechos"] += size
                            P["a_hechos"] = 0
                            P["estados"][n] = "ok"
                            P["ok"] += 1
                        break
                    except Cancelado:
                        with LOCK:
                            P["estados"][n] = "pendiente"
                            P["a_hechos"] = 0
                        break
                    except OSError as e:
                        motivo = " ".join(str(e).split())
                        with LOCK:
                            P["errores"][n] = f"{motivo} (intento {intento}/{intentos})"
                            P["a_hechos"] = 0
                        # Sin tarjeta o sin espacio fallarían todos: mejor parar.
                        grave = ""
                        if e.errno == errno.ENOSPC:
                            grave = "No queda espacio en el destino."
                        elif not carpeta_legible(origen):
                            grave = "La tarjeta dejó de responder o se desconectó."
                        if grave:
                            with LOCK:
                                P["estados"][n] = "pendiente"
                            flog.write(f"DETENIDO  {grave}\n")
                            raise RuntimeError(grave + " Revísalo y vuelve a pulsar «Copiar» "
                                               "para continuar.")
                        if intento < intentos:
                            CANCELAR.wait(3 * intento)
                else:
                    flog.write(f"ERR {n}\t{size}\t{motivo}\n")
                    flog.flush()
                    with LOCK:
                        P["total"] -= size
                        P["estados"][n] = "error"
                        P["fallos"] += 1
            if CANCELAR.is_set():
                flog.write("CANCELADO\n")
    except Exception as e:
        with LOCK:
            P["error_general"] = str(e)
    finally:
        with LOCK:
            P.update(activo=False, terminado=True, cancelado=CANCELAR.is_set(),
                     actual="", fin=time.time())


def iniciar(origen, destino, nombres, verificar, omitir):
    with LOCK:
        if PROG.get("activo"):
            raise ValueError("Ya hay una copia en curso")
        CANCELAR.clear()
        PROG.clear()
        PROG.update(activo=True, terminado=False, cancelado=False, n=len(nombres), i=0,
                    actual="", a_tam=0, a_hechos=0, total=0, hechos=0, saltado_bytes=0,
                    t0=None, inicio=time.time(), fin=None, ok=0, saltados=0, fallos=0,
                    estados={n: "pendiente" for n in nombres}, errores={},
                    error_general="", destino=str(destino), verificar=verificar)
    threading.Thread(target=trabajo, args=(origen, destino, nombres, verificar, omitir),
                     daemon=True).start()


def progreso():
    with LOCK:
        p = json.loads(json.dumps(PROG))
    if "total" not in p:
        return p
    ahora = p.get("fin") or time.time()
    bytes_tot = p["hechos"] + p["a_hechos"]
    copiados = bytes_tot - p["saltado_bytes"]
    dur = (ahora - p["t0"]) if p.get("t0") else 0
    vel = copiados / dur if dur > 0.5 else 0
    p.update(bytes=bytes_tot, vel=vel,
             eta=((p["total"] - bytes_tot) / vel) if vel > 0 else None,
             transcurrido=ahora - p["inicio"])
    return p


# ---------------------------------------------------------------- servidor
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def enviar(self, codigo, cuerpo, tipo="application/json; charset=utf-8"):
        data = cuerpo if isinstance(cuerpo, bytes) else json.dumps(cuerpo).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def autorizado(self):
        return secrets.compare_digest(self.headers.get("X-Token", ""), TOKEN)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            if parse_qs(u.query).get("t", [""])[0] != TOKEN:
                return self.enviar(403, b"Abre el enlace que mostro la ventana del copiador.",
                                   "text/plain")
            return self.enviar(200, HTML.replace("__TOKEN__", TOKEN).encode(),
                               "text/html; charset=utf-8")
        if not self.autorizado():
            return self.enviar(403, {"error": "no autorizado"})
        if u.path == "/api/estado":
            sds = buscar_sd()
            return self.enviar(200, {"origen": sds[0] if sds else "", "sds": sds,
                                     "destino": str(CARPETA_SCRIPT),
                                     "libre": espacio_libre(CARPETA_SCRIPT),
                                     "so": "mac" if ES_MAC else "win" if ES_WINDOWS else "otro"})
        if u.path == "/api/progreso":
            return self.enviar(200, progreso())
        self.enviar(404, {"error": "no existe"})

    def do_POST(self):
        if not self.autorizado():
            return self.enviar(403, {"error": "no autorizado"})
        try:
            largo = int(self.headers.get("Content-Length", 0))
            datos = json.loads(self.rfile.read(largo) or b"{}")
            ruta = urlparse(self.path).path
            if ruta == "/api/listar":
                return self.enviar(200, {"files": listar(datos["origen"], datos["destino"]),
                                         "libre": espacio_libre(datos["destino"])})
            if ruta == "/api/elegir":
                r = elegir_carpeta(datos.get("inicial", ""))
                return self.enviar(200, {"ruta": r, "libre": espacio_libre(r) if r else 0})
            if ruta == "/api/copiar":
                nombres = [n for n in datos["archivos"] if "/" not in n and "\\" not in n]
                if not nombres:
                    raise ValueError("No hay archivos seleccionados")
                iniciar(datos["origen"], datos["destino"], nombres, bool(datos.get("verificar")),
                        bool(datos.get("omitir")))
                return self.enviar(200, {"ok": True})
            if ruta == "/api/cancelar":
                CANCELAR.set()
                return self.enviar(200, {"ok": True})
            if ruta == "/api/abrir":
                abrir_carpeta(datos["ruta"])
                return self.enviar(200, {"ok": True})
            if ruta == "/api/salir":
                CANCELAR.set()
                self.enviar(200, {"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            self.enviar(404, {"error": "no existe"})
        except Exception as e:
            self.enviar(400, {"error": str(e)})


def puerto_libre(inicio=8765):
    for p in range(inicio, inicio + 50):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise RuntimeError("No encontré un puerto libre")


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    puerto = puerto_libre()
    srv = ThreadingHTTPServer(("127.0.0.1", puerto), Handler)
    url = f"http://127.0.0.1:{puerto}/?t={TOKEN}"
    print("\n  Copiador SD abierto en tu navegador.")
    print(f"  Si no se abrió, copia este enlace:\n  {url}\n")
    print("  Para cerrar: botón «Salir» en la página, o Ctrl+C aquí.\n")
    if not os.environ.get("COPIADOR_NO_ABRIR"):
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        CANCELAR.set()
        time.sleep(0.5)
    print("  Copiador cerrado.")


# ---------------------------------------------------------------- interfaz
HTML = r"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Copiador SD</title>
<style>
:root{--bg:#f5f6f8;--card:#fff;--fg:#17191c;--muted:#6b7280;--line:#e6e8ec;--soft:#f0f2f5;
--accent:#2563eb;--accent2:#1d4ed8;--ok:#15803d;--okbg:#dcfce7;--warn:#b45309;--warnbg:#fef3c7;
--err:#b91c1c;--errbg:#fee2e2;--info:#1d4ed8;--infobg:#dbeafe;--bar:#e6e8ec;
--foto:#0e7490;--raw:#7c3aed;--video:#c2410c;--preview:#64748b;--otro:#64748b}
@media (prefers-color-scheme:dark){:root{--bg:#0e1013;--card:#16191e;--fg:#e7e9ec;--muted:#9aa2ad;
--line:#262a31;--soft:#1d2127;--accent:#4f8cff;--accent2:#6a9dff;--ok:#4ade80;--okbg:#12301d;
--warn:#fbbf24;--warnbg:#33270c;--err:#f87171;--errbg:#3a1414;--info:#93b4ff;--infobg:#172440;
--bar:#262a31;--foto:#22d3ee;--raw:#a78bfa;--video:#fb923c;--preview:#94a3b8;--otro:#94a3b8}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
header{position:sticky;top:0;z-index:10;display:flex;align-items:center;gap:12px;
padding:12px 20px;background:color-mix(in srgb,var(--card) 88%,transparent);
backdrop-filter:blur(10px);border-bottom:1px solid var(--line)}
header h1{font-size:16px;margin:0;font-weight:650;letter-spacing:-.01em}
.logo{width:28px;height:28px;border-radius:8px;background:var(--accent);display:grid;place-items:center;color:#fff}
.sp{flex:1}
main{max-width:980px;margin:0 auto;padding:20px 16px 130px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px;margin-bottom:16px}
.card h2{font-size:13px;font-weight:600;color:var(--muted);text-transform:uppercase;letter-spacing:.05em;margin:0 0 12px}
.paths{display:grid;grid-template-columns:1fr 1fr;gap:12px}
@media (max-width:720px){.paths{grid-template-columns:1fr}}
.path{border:1px solid var(--line);border-radius:10px;padding:12px;background:var(--soft);min-width:0}
.path .k{font-size:12px;color:var(--muted);display:flex;align-items:center;gap:6px}
.path .v{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12.5px;margin:6px 0 10px;
overflow-wrap:anywhere;min-height:18px}
.path .row2{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.btn{appearance:none;border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:8px;
padding:7px 12px;font:inherit;font-size:13px;cursor:pointer;display:inline-flex;align-items:center;gap:6px}
.btn:hover{border-color:var(--muted)}
.btn.primary{background:var(--accent);border-color:var(--accent);color:#fff;font-weight:600;padding:10px 18px;font-size:14px}
.btn.primary:hover{background:var(--accent2)}
.btn:disabled{opacity:.45;cursor:not-allowed}
.btn.danger{color:var(--err)}
.btn.small{padding:4px 9px;font-size:12px}
.pill{font-size:12px;padding:3px 10px;border-radius:99px;background:var(--soft);color:var(--muted);white-space:nowrap}
.pill.ok{background:var(--okbg);color:var(--ok)}.pill.warn{background:var(--warnbg);color:var(--warn)}
.toolbar{display:flex;flex-wrap:wrap;gap:10px 16px;align-items:center;margin-bottom:12px}
.field{display:flex;align-items:center;gap:6px;font-size:13px;color:var(--muted)}
input[type=date]{font:inherit;font-size:13px;padding:5px 8px;border:1px solid var(--line);border-radius:8px;
background:var(--card);color:var(--fg)}
.chips{display:flex;flex-wrap:wrap;gap:6px}
.chip{border:1px solid var(--line);background:var(--card);border-radius:99px;padding:4px 10px;font-size:12.5px;
cursor:pointer;display:inline-flex;gap:6px;align-items:center;color:var(--fg)}
.chip .dot{width:8px;height:8px;border-radius:50%}
.chip.off{opacity:.45;text-decoration:line-through}
.chip b{font-weight:600;color:var(--muted)}
.list{border:1px solid var(--line);border-radius:10px;overflow:clip}
.day{display:flex;align-items:center;gap:10px;padding:9px 12px;background:var(--soft);
border-top:1px solid var(--line);position:sticky;top:53px;z-index:2}
.day:first-child{border-top:0}
.day label{display:flex;align-items:center;gap:8px;font-weight:600;cursor:pointer}
.day .muted{margin-left:auto}
.row{display:grid;grid-template-columns:22px 40px minmax(0,1fr) 50px 80px 120px;gap:10px;align-items:center;
padding:7px 12px;border-top:1px solid var(--line);cursor:pointer}
.row:hover{background:var(--soft)}
.row .name{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12.5px;overflow:hidden;
text-overflow:ellipsis;white-space:nowrap}
.row .time,.row .size{color:var(--muted);font-size:12.5px;text-align:right;font-variant-numeric:tabular-nums}
.row .st{text-align:right}
@media (max-width:640px){.row{grid-template-columns:22px 40px minmax(0,1fr) 70px}.row .time,.row .st{display:none}}
.tag{font-size:10.5px;font-weight:700;letter-spacing:.03em;border-radius:5px;padding:2px 0;text-align:center;
color:var(--c);background:color-mix(in srgb,var(--c) 14%,transparent)}
.t-foto{--c:var(--foto)}.t-raw{--c:var(--raw)}.t-video{--c:var(--video)}.t-preview{--c:var(--preview)}.t-otro{--c:var(--otro)}
.b{font-size:11.5px;padding:2px 8px;border-radius:99px;white-space:nowrap}
.b-dest{background:var(--soft);color:var(--muted)}
.b-ok{background:var(--okbg);color:var(--ok)}
.b-copy{background:var(--infobg);color:var(--info)}
.b-err{background:var(--errbg);color:var(--err)}
.b-skip{background:var(--soft);color:var(--muted)}
.b-pend{color:var(--muted)}
input[type=checkbox]{width:16px;height:16px;accent-color:var(--accent);cursor:pointer;margin:0}
.locked .row,.locked .day label{pointer-events:none}
.locked input[type=checkbox]{opacity:.5}
.muted{color:var(--muted);font-size:12.5px}
.empty{padding:40px;text-align:center;color:var(--muted)}
footer{position:fixed;left:0;right:0;bottom:0;z-index:10;background:color-mix(in srgb,var(--card) 92%,transparent);
backdrop-filter:blur(10px);border-top:1px solid var(--line)}
footer .in{max-width:980px;margin:0 auto;padding:12px 16px;display:flex;align-items:center;gap:16px;flex-wrap:wrap}
.sum b{font-size:15px}
.check{display:flex;align-items:center;gap:6px;font-size:13px;color:var(--muted);cursor:pointer}
.hidden{display:none!important}
#prog .top{display:flex;align-items:flex-start;gap:12px;margin-bottom:14px}
#prog .top .t{font-size:18px;font-weight:650}
#prog .cur{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12.5px;color:var(--muted);overflow-wrap:anywhere}
.lbl{display:flex;justify-content:space-between;font-size:12.5px;color:var(--muted);margin:10px 0 5px}
.bar{height:8px;background:var(--bar);border-radius:99px;overflow:hidden}
.bar.big{height:14px}
.bar i{display:block;height:100%;width:0;background:var(--accent);border-radius:99px;transition:width .35s ease}
.bar.done i{background:var(--ok)}
.vel{margin-top:16px}
.vel .cab{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap;margin-bottom:6px;font-size:12.5px;color:var(--muted)}
.vel .cab b{font-size:18px;color:var(--fg);font-variant-numeric:tabular-nums}
.vel .plot{position:relative;height:130px;border:1px solid var(--line);border-radius:10px;overflow:hidden;background:var(--card)}
.vel svg{position:absolute;inset:0;width:100%;height:100%;display:block}
.vel svg *{vector-effect:non-scaling-stroke}
.vel .grid{stroke:var(--line);stroke-width:1;fill:none}
.vel .marca{stroke:var(--muted);stroke-width:1;stroke-dasharray:3 3;fill:none;opacity:.7}
.vel .area{fill:var(--accent);opacity:.15}
.vel .linea{fill:none;stroke:var(--accent);stroke-width:2;stroke-linejoin:round}
.vel .cruz{stroke:var(--muted);stroke-width:1}
.vel .tope{position:absolute;right:8px;top:5px;font-size:11.5px;color:var(--muted);background:var(--card);padding:0 4px;border-radius:4px}
.vel .punto{position:absolute;width:10px;height:10px;margin:-5px 0 0 -5px;border-radius:50%;background:var(--accent);border:2px solid var(--card);pointer-events:none}
.vel .tip{position:absolute;top:8px;background:var(--fg);color:var(--bg);font-size:12px;padding:5px 8px;border-radius:7px;pointer-events:none;white-space:nowrap}
.vel .eje{display:flex;justify-content:space-between;font-size:11.5px;color:var(--muted);margin-top:4px}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-top:16px}
@media (max-width:640px){.stats{grid-template-columns:repeat(2,1fr)}}
.stat{background:var(--soft);border-radius:10px;padding:10px 12px}
.stat b{display:block;font-size:18px;font-variant-numeric:tabular-nums}
.stat span{font-size:12px;color:var(--muted)}
.fin{margin-top:14px;padding:12px;border-radius:10px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.fin.ok{background:var(--okbg);color:var(--ok)}.fin.warn{background:var(--warnbg);color:var(--warn)}
.fin.err{background:var(--errbg);color:var(--err)}
.fin .sp{flex:1}
.errs{margin-top:10px;font-size:12.5px;color:var(--err)}
#toast{position:fixed;left:50%;bottom:90px;transform:translateX(-50%);background:var(--fg);color:var(--bg);
padding:10px 16px;border-radius:10px;font-size:13px;z-index:20;opacity:0;transition:opacity .2s;pointer-events:none;max-width:90vw}
#toast.on{opacity:1}
.hint{font-size:12.5px;color:var(--muted);margin-top:10px}
</style></head>
<body>
<header>
  <div class="logo"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M7 3h8l4 4v14H7z"/><path d="M10 3v4M13 3v4"/></svg></div>
  <h1>Copiador SD</h1>
  <span id="sdPill" class="pill">Buscando tarjeta…</span>
  <span class="sp"></span>
  <button class="btn small" id="bSalir">Salir</button>
</header>

<main>
  <section id="prog" class="card hidden">
    <div class="top">
      <div style="flex:1;min-width:0">
        <div class="t" id="pTitulo">Copiando…</div>
        <div class="cur" id="pActual"></div>
      </div>
      <button class="btn danger" id="bCancelar">Cancelar</button>
    </div>
    <div class="lbl"><span>Archivo actual</span><span id="pA"></span></div>
    <div class="bar"><i id="barA"></i></div>
    <div class="lbl"><span id="pCuenta">Total</span><span id="pT"></span></div>
    <div class="bar big" id="barTw"><i id="barT"></i></div>
    <div class="vel">
      <div class="cab"><b id="vAhora">–</b><span>velocidad actual</span><span class="sp"></span><span id="vMax"></span></div>
      <div class="plot" id="vPlot" role="img" aria-label="Velocidad de copiado">
        <svg viewBox="0 0 600 100" preserveAspectRatio="none" aria-hidden="true">
          <path class="grid" id="vGrid"/><path class="marca" id="vMarcas"/>
          <path class="area" id="vArea"/><path class="linea" id="vLinea"/>
          <line class="cruz hidden" id="vCruz" y1="0" y2="100"/>
        </svg>
        <span class="tope" id="vTope"></span>
        <span class="punto hidden" id="vPunto"></span><span class="tip hidden" id="vTip"></span>
      </div>
      <div class="eje"><span>hace 60 s</span><span>línea punteada: empieza otro archivo</span><span id="vFin">ahora</span></div>
    </div>
    <div class="stats">
      <div class="stat"><b id="sVel">–</b><span>velocidad media</span></div>
      <div class="stat"><b id="sEta">–</b><span>tiempo restante</span></div>
      <div class="stat"><b id="sBytes">–</b><span>copiado</span></div>
      <div class="stat"><b id="sTiempo">–</b><span>transcurrido</span></div>
    </div>
    <div id="pFin" class="fin hidden"></div>
    <div id="pErr" class="errs"></div>
  </section>

  <section class="card">
    <h2>Origen y destino</h2>
    <div class="paths">
      <div class="path">
        <div class="k">Copiar desde (tarjeta)</div>
        <div class="v" id="vOrigen"></div>
        <div class="row2">
          <button class="btn small" id="bOrigen">Cambiar…</button>
          <button class="btn small" id="bBuscar">Buscar tarjeta</button>
        </div>
      </div>
      <div class="path">
        <div class="k">Guardar en</div>
        <div class="v" id="vDestino"></div>
        <div class="row2">
          <button class="btn small" id="bDestino">Cambiar…</button>
          <button class="btn small" id="bAbrir">Abrir carpeta</button>
          <span class="muted" id="vLibre"></span>
        </div>
      </div>
    </div>
  </section>

  <section class="card">
    <h2>Archivos</h2>
    <div class="toolbar">
      <label class="field">Desde <input type="date" id="desde"></label>
      <label class="field">Hasta <input type="date" id="hasta"></label>
      <button class="btn small" id="bLimpiar">Todas las fechas</button>
      <span class="sp"></span>
      <button class="btn small" id="bTodos">Marcar todos</button>
      <button class="btn small hidden" id="bFallidos"></button>
      <button class="btn small" id="bNinguno">Ninguno</button>
    </div>
    <div class="toolbar"><div class="chips" id="chips"></div><span class="sp"></span>
      <label class="check"><input type="checkbox" id="ocultar" checked> Ocultar ya copiados</label></div>
    <div class="hint" id="yaHint"></div>
    <div id="lista" class="list"><div class="empty">Conecta la tarjeta o elige la carpeta de origen.</div></div>
    <div class="hint">Los videos .insv vienen en pares (_00_ y _10_, uno por lente): copia los dos.
      Los .lrv son vistas previas de baja calidad y se pueden omitir.</div>
  </section>
</main>

<footer><div class="in">
  <div class="sum"><b id="fSel">0 archivos</b> <span class="muted" id="fTam"></span></div>
  <span class="sp" style="flex:1"></span>
  <label class="check" title="Si un archivo falla, pasa al siguiente sin reintentar y lo anota en copiados_checklist.txt"><input type="checkbox" id="omitir" checked> Omitir los que den error</label>
  <label class="check"><input type="checkbox" id="verificar"> Verificar cada archivo (más lento)</label>
  <button class="btn primary" id="bCopiar" disabled>Copiar</button>
</div></footer>
<div id="toast"></div>

<script>
const T="__TOKEN__";
const $=s=>document.querySelector(s);
const esc=s=>String(s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmt=b=>{const u=["B","KB","MB","GB","TB"];let i=0;while(b>=1024&&i<4){b/=1024;i++}return (i?b.toFixed(1):b)+" "+u[i]};
const fmtT=s=>{if(s==null||!isFinite(s))return"–";s=Math.max(0,Math.round(s));const h=Math.floor(s/3600),m=Math.floor(s%3600/60),x=s%60;
  return h?`${h} h ${String(m).padStart(2,"0")} min`:m?`${m} min ${String(x).padStart(2,"0")} s`:`${x} s`};
const TIPOS={foto:["360","Fotos 360°"],raw:["RAW","RAW .dng"],video:["VID","Videos 360°"],preview:["LRV","Vistas previas"],otro:["···","Otros"]};
const S={origen:"",destino:"",files:[],sel:new Set(),tipos:new Set(Object.keys(TIPOS)),libre:0,activo:false,estados:{},timer:null};

async function api(p,b){
  const r=await fetch(p,{method:b?"POST":"GET",headers:{"X-Token":T,"Content-Type":"application/json"},body:b?JSON.stringify(b):undefined});
  const j=await r.json(); if(!r.ok||j.error) throw new Error(j.error||r.statusText); return j;
}
let tt; function toast(m){const t=$("#toast");t.textContent=m;t.classList.add("on");clearTimeout(tt);tt=setTimeout(()=>t.classList.remove("on"),3500)}

function pintarRutas(){
  $("#vOrigen").textContent=S.origen||"No se encontró la tarjeta. Conéctala y pulsa «Buscar tarjeta», o elige la carpeta DCIM/Camera01.";
  $("#vDestino").textContent=S.destino;
  $("#vLibre").textContent=S.libre?`${fmt(S.libre)} libres`:"";
  const p=$("#sdPill");
  if(S.origen){p.className="pill ok";p.textContent="Tarjeta lista"}else{p.className="pill warn";p.textContent="Sin tarjeta"}
}

async function cargar(){
  if(!S.origen){S.files=[];pintarChips();pintarLista();return}
  $("#lista").innerHTML='<div class="empty">Leyendo la tarjeta…</div>';
  try{
    const r=await api("/api/listar",{origen:S.origen,destino:S.destino});
    S.files=r.files;S.libre=r.libre;S.estados={};
    S.sel=new Set(r.files.filter(f=>!f.d).map(f=>f.n));
    pintarRutas();pintarChips();pintarLista();
  }catch(e){$("#lista").innerHTML=`<div class="empty">${esc(e.message)}</div>`}
}

function filtrados(){
  const d1=$("#desde").value,d2=$("#hasta").value;
  return S.files.filter(f=>S.tipos.has(f.t)&&(!d1||f.f>=d1)&&(!d2||f.f<=d2));
}
const copiado=f=>f.d==="dest";
function visibles(){const o=$("#ocultar").checked;return filtrados().filter(f=>!o||!copiado(f))}

function pintarChips(){
  const c={};S.files.forEach(f=>c[f.t]=(c[f.t]||0)+1);
  $("#chips").innerHTML=Object.keys(TIPOS).filter(k=>c[k]).map(k=>
    `<button class="chip t-${k} ${S.tipos.has(k)?"":"off"}" data-t="${k}"><span class="dot" style="background:var(--c)"></span>${TIPOS[k][1]} <b>${c[k]}</b></button>`).join("");
}

function fechaLarga(f){const [y,m,d]=f.split("-").map(Number);
  const t=new Date(y,m-1,d).toLocaleDateString("es",{weekday:"long",day:"numeric",month:"long",year:"numeric"});
  return t[0].toUpperCase()+t.slice(1)}

function badge(f){
  const e=S.estados[f.n];
  if(e==="ok")return'<span class="b b-ok">✓ Copiado</span>';
  if(e==="copiando")return'<span class="b b-copy">Copiando…</span>';
  if(e==="verificando")return'<span class="b b-copy">Verificando…</span>';
  if(e==="saltado")return'<span class="b b-skip">Ya estaba</span>';
  if(e==="error")return'<span class="b b-err">✕ Error</span>';
  if(e==="pendiente")return'<span class="b b-pend">En cola</span>';
  if(f.d==="dest")return'<span class="b b-dest">Ya en destino</span>';
  if(f.e)return`<span class="b b-err" title="${esc(f.e)}">Falló antes</span>`;
  if(f.d==="check")return'<span class="b b-dest">Copiado antes</span>';
  return"";
}

function pintarLista(){
  const vis=visibles(),fil=filtrados(),ya=fil.filter(copiado).length;
  $("#yaHint").textContent=S.files.length?`En este filtro: ${ya} ya copiados · ${fil.length-ya} pendientes`:"";
  const nf=fil.filter(f=>f.e).length;$("#bFallidos").classList.toggle("hidden",!nf);$("#bFallidos").textContent=`Marcar solo fallidos (${nf})`;
  if(!S.files.length){$("#lista").innerHTML='<div class="empty">No hay archivos para mostrar.</div>';resumen();return}
  if(!vis.length){$("#lista").innerHTML='<div class="empty">'+(fil.length?"Todo lo de este filtro ya está copiado.":"Ningún archivo coincide con el filtro.")+'</div>';resumen();return}
  const dias=new Map();vis.forEach(f=>{if(!dias.has(f.f))dias.set(f.f,[]);dias.get(f.f).push(f)});
  let h="";
  for(const [d,fs] of dias){
    const tam=fs.reduce((a,f)=>a+f.s,0);
    h+=`<div class="day"><label><input type="checkbox" class="daycb" data-day="${d}"> ${esc(fechaLarga(d))}</label><span class="muted">${fs.length} archivos · ${fmt(tam)}</span></div>`;
    for(const f of fs){
      h+=`<label class="row" data-n="${esc(f.n)}"><input type="checkbox" ${S.sel.has(f.n)?"checked":""} ${copiado(f)?"disabled":""}>`+
         `<span class="tag t-${f.t}">${TIPOS[f.t][0]}</span><span class="name" title="${esc(f.n)}">${esc(f.n)}</span>`+
         `<span class="time">${f.h}</span><span class="size">${fmt(f.s)}</span><span class="st">${badge(f)}</span></label>`;
    }
  }
  $("#lista").innerHTML=h;
  marcarDias(vis);resumen();
}

function marcarDias(vis){
  vis=vis||visibles();
  document.querySelectorAll(".daycb").forEach(cb=>{
    const fs=vis.filter(f=>f.f===cb.dataset.day&&!copiado(f)),n=fs.filter(f=>S.sel.has(f.n)).length;
    cb.disabled=!fs.length;cb.checked=n===fs.length&&n>0;cb.indeterminate=n>0&&n<fs.length;
  });
}

function seleccionados(){return visibles().filter(f=>S.sel.has(f.n))}

function resumen(){
  const s=seleccionados(),tam=s.reduce((a,f)=>a+f.s,0);
  $("#fSel").textContent=`${s.length} ${s.length===1?"archivo":"archivos"}`;
  let txt=s.length?`· ${fmt(tam)}`:"";
  if(S.libre&&tam>S.libre)txt+=" · no cabe en el destino";
  $("#fTam").textContent=txt;
  $("#bCopiar").disabled=S.activo||!s.length||(S.libre&&tam>S.libre);
}

$("#lista").addEventListener("change",e=>{
  const cb=e.target;
  if(cb.classList.contains("daycb")){
    visibles().filter(f=>f.f===cb.dataset.day&&!copiado(f)).forEach(f=>cb.checked?S.sel.add(f.n):S.sel.delete(f.n));
    document.querySelectorAll(".row").forEach(r=>{const f=S.files.find(x=>x.n===r.dataset.n);if(f&&f.f===cb.dataset.day&&!copiado(f))r.querySelector("input").checked=cb.checked});
  }else{
    const n=cb.closest(".row").dataset.n;cb.checked?S.sel.add(n):S.sel.delete(n);
  }
  marcarDias();resumen();
});
$("#chips").addEventListener("click",e=>{const b=e.target.closest(".chip");if(!b)return;
  const t=b.dataset.t;S.tipos.has(t)?S.tipos.delete(t):S.tipos.add(t);pintarChips();pintarLista()});
["#desde","#hasta"].forEach(s=>$(s).addEventListener("change",pintarLista));
$("#bLimpiar").onclick=()=>{$("#desde").value="";$("#hasta").value="";pintarLista()};
$("#ocultar").onchange=pintarLista;
$("#bFallidos").onclick=()=>{S.sel=new Set(filtrados().filter(f=>f.e).map(f=>f.n));pintarLista()};
$("#bTodos").onclick=()=>{visibles().filter(f=>!copiado(f)).forEach(f=>S.sel.add(f.n));pintarLista()};
$("#bNinguno").onclick=()=>{visibles().forEach(f=>S.sel.delete(f.n));pintarLista()};

async function elegir(cual){
  const r=await api("/api/elegir",{inicial:cual==="origen"?S.origen:S.destino});
  if(!r.ruta)return;
  if(cual==="origen")S.origen=r.ruta;else{S.destino=r.ruta;S.libre=r.libre}
  pintarRutas();cargar();
}
$("#bOrigen").onclick=()=>elegir("origen").catch(e=>toast(e.message));
$("#bDestino").onclick=()=>elegir("destino").catch(e=>toast(e.message));
$("#bBuscar").onclick=async()=>{const e=await api("/api/estado");
  if(e.origen){S.origen=e.origen;pintarRutas();cargar();toast(e.sds.length>1?"Hay varias tarjetas; usé "+e.origen:"Tarjeta encontrada")}
  else toast("No encuentro ninguna tarjeta con DCIM/Camera01")};
$("#bAbrir").onclick=()=>api("/api/abrir",{ruta:S.destino}).catch(e=>toast(e.message));

$("#bCopiar").onclick=async()=>{
  const nombres=seleccionados().map(f=>f.n);
  try{
    await api("/api/copiar",{origen:S.origen,destino:S.destino,archivos:nombres,verificar:$("#verificar").checked,omitir:$("#omitir").checked});
    S.activo=true;bloquear(true);$("#prog").classList.remove("hidden");$("#pFin").classList.add("hidden");
    window.scrollTo({top:0,behavior:"smooth"});poll();
  }catch(e){toast(e.message)}
};
$("#bCancelar").onclick=()=>{api("/api/cancelar",{});$("#pTitulo").textContent="Cancelando…"};
$("#bSalir").onclick=async()=>{
  if(S.activo&&!confirmarSalir())return;
  try{await api("/api/salir",{})}catch(e){}
  document.body.innerHTML='<main><div class="card" style="margin-top:40px;text-align:center"><h1 style="font-size:20px">Copiador cerrado</h1><p class="muted">Ya puedes cerrar esta pestaña.</p></div></main>';
};
function confirmarSalir(){return window.confirm("Hay una copia en curso. ¿Cancelarla y salir?")}

function bloquear(b){$("#lista").classList.toggle("locked",b);
  ["#bOrigen","#bDestino","#bBuscar","#bTodos","#bNinguno","#bLimpiar","#desde","#hasta","#ocultar","#omitir","#bFallidos","#verificar"].forEach(s=>$(s).disabled=b);resumen()}

/* ---------- Gráfica de velocidad: últimos 60 s ---------- */
const VENT=60000,V={id:null,crudo:[],h:[],marcas:[],arch:"",max:0,t:0,cima:1,x:null};
const mbs=v=>v/1048576<10?(v/1048576).toFixed(1)+" MB/s":Math.round(v/1048576)+" MB/s";
function cimaBonita(v){const m=Math.max(v/1048576*1.1,1),e=10**Math.floor(Math.log10(m));return[1,1.5,2,3,4,5,7.5,10].find(k=>k*e>=m)*e*1048576}
function medir(p,t=Date.now()){
  if(V.id!==p.inicio)Object.assign(V,{id:p.inicio,crudo:[],h:[],marcas:[],arch:"",max:0});
  if(p.activo){
    V.t=t;const b=p.bytes-p.saltado_bytes,u=V.crudo.at(-1);
    if(u&&b<u.b)V.crudo=[];                    // un archivo falló y su avance se descartó
    V.crudo.push({t,b});
    while(V.crudo.length>2&&t-V.crudo[1].t>=1500)V.crudo.shift();
    const a=V.crudo[0],v=t>a.t?(b-a.b)/(t-a.t)*1000:0;
    if(p.actual&&p.actual!==V.arch){if(V.arch)V.marcas.push(t);V.arch=p.actual}
    V.h.push({t,v,n:p.actual});V.max=Math.max(V.max,v);
    while(V.h.length>2&&V.h[1].t<t-VENT)V.h.shift();
    V.marcas=V.marcas.filter(m=>m>t-VENT);
  }
  $("#vFin").textContent=p.activo?"ahora":"final";
  pintarVel(p.activo);
}
function pintarVel(activo){
  const X=t=>600-(V.t-t)/VENT*600,Y=v=>100-v/V.cima*100,h=V.h,u=h.at(-1);
  V.cima=cimaBonita(Math.max(0,...h.map(q=>q.v)));
  let g="";for(let i=1;i<4;i++)g+=`M0 ${i*25}H600`;
  for(let x=600-(V.t%10000)/VENT*600;x>0;x-=100)g+=`M${x.toFixed(1)} 0V100`;
  $("#vGrid").setAttribute("d",g);
  $("#vMarcas").setAttribute("d",V.marcas.map(m=>`M${X(m).toFixed(1)} 0V100`).join(""));
  const l=h.map((q,i)=>`${i?"L":"M"}${X(q.t).toFixed(1)} ${Y(q.v).toFixed(1)}`).join("");
  $("#vLinea").setAttribute("d",l);
  $("#vArea").setAttribute("d",h.length>1?`${l}L${X(u.t).toFixed(1)} 100L${X(h[0].t).toFixed(1)} 100Z`:"");
  $("#vTope").textContent=mbs(V.cima);
  $("#vAhora").textContent=activo&&u?mbs(u.v):"–";
  $("#vMax").textContent=V.max?"máxima: "+mbs(V.max):"";
  $("#vPlot").setAttribute("aria-label",`Velocidad de copiado: ${u?mbs(u.v):"sin datos"}, máxima ${mbs(V.max)}`);
  pintarCruz();
}
function pintarCruz(){
  const ver=V.x!=null&&V.h.length>0;["#vCruz","#vPunto","#vTip"].forEach(s=>$(s).classList.toggle("hidden",!ver));
  if(!ver)return;
  const t=V.t-(1-V.x)*VENT,q=V.h.reduce((a,b)=>Math.abs(b.t-t)<Math.abs(a.t-t)?b:a),x=Math.max(0,1-(V.t-q.t)/VENT);
  $("#vCruz").setAttribute("x1",x*600);$("#vCruz").setAttribute("x2",x*600);
  $("#vPunto").style.left=x*100+"%";$("#vPunto").style.top=100-q.v/V.cima*100+"%";
  const s=Math.round((V.t-q.t)/1000),tip=$("#vTip");
  tip.textContent=`${mbs(q.v)} · ${s?`${s} s antes`:$("#vFin").textContent}${q.n?" · "+q.n:""}`;
  tip.style.left=x<.5?`calc(${x*100}% + 10px)`:"auto";tip.style.right=x<.5?"auto":`calc(${(1-x)*100}% + 10px)`;
}
$("#vPlot").addEventListener("pointermove",e=>{const r=$("#vPlot").getBoundingClientRect();V.x=Math.min(1,Math.max(0,(e.clientX-r.left)/r.width));pintarCruz()});
$("#vPlot").addEventListener("pointerleave",()=>{V.x=null;pintarCruz()});

function poll(){clearInterval(S.timer);S.timer=setInterval(tick,500);tick()}
async function tick(){
  let p;try{p=await api("/api/progreso")}catch(e){return}
  if(!("n" in p))return;
  $("#prog").classList.remove("hidden");
  const fa=p.a_tam?p.a_hechos/p.a_tam:0,ft=p.total?p.bytes/p.total:0;
  $("#barA").style.width=(fa*100)+"%";$("#barT").style.width=(ft*100)+"%";
  $("#pA").textContent=p.actual?Math.floor(fa*100)+"%":"";
  $("#pT").textContent=(ft*100).toFixed(1)+"%";
  $("#pCuenta").textContent=`Total · archivo ${p.i} de ${p.n}`;
  $("#pActual").textContent=p.actual||"";
  medir(p);
  $("#sVel").textContent=p.vel?(p.vel/1048576).toFixed(1)+" MB/s":"–";
  $("#sEta").textContent=p.activo?fmtT(p.eta):"–";
  $("#sBytes").textContent=`${fmt(p.bytes)} de ${fmt(p.total)}`;
  $("#sTiempo").textContent=fmtT(p.transcurrido);
  const errs=Object.entries(p.errores||{});
  $("#pErr").innerHTML=errs.map(([n,m])=>`${esc(n)}: ${esc(m)}`).join("<br>");
  S.estados=p.estados||{};
  document.querySelectorAll(".row").forEach(r=>{const f=S.files.find(x=>x.n===r.dataset.n);if(f)r.querySelector(".st").innerHTML=badge(f)});
  if(p.activo){S.activo=true;bloquear(true);$("#pTitulo").textContent=p.estados[p.actual]==="verificando"?"Verificando…":"Copiando…";return}
  clearInterval(S.timer);S.activo=false;bloquear(false);
  $("#pActual").textContent="";$("#barA").style.width="0";
  const fin=$("#pFin");fin.classList.remove("hidden");
  const det=`${p.ok} copiados · ${p.saltados} ya estaban · ${p.fallos} con error`;
  if(p.error_general){fin.className="fin err";$("#pTitulo").textContent="Hubo un problema";fin.innerHTML=`<span>${esc(p.error_general)}</span>`}
  else if(p.cancelado){fin.className="fin warn";$("#pTitulo").textContent="Copia cancelada";
    fin.innerHTML=`<span>${det}. Vuelve a pulsar «Copiar» para continuar donde se quedó.</span>`}
  else if(p.fallos){fin.className="fin err";$("#pTitulo").textContent="Terminado con errores";
    fin.innerHTML=`<span>${det}. Los que fallaron quedaron anotados en copiados_checklist.txt. Pulsa «Actualizar lista» y luego «Marcar solo fallidos» para reintentarlos.</span>`}
  else{fin.className="fin ok";$("#pTitulo").textContent="¡Copia terminada!";$("#barTw").classList.add("done");
    fin.innerHTML=`<span>${det} en ${fmtT(p.transcurrido)}.</span>`}
  fin.innerHTML+=`<span class="sp"></span><button class="btn small" id="bAbrir2">Abrir carpeta</button><button class="btn small" id="bRecargar">Actualizar lista</button>`;
  $("#bAbrir2").onclick=()=>api("/api/abrir",{ruta:p.destino});
  $("#bRecargar").onclick=()=>{$("#barTw").classList.remove("done");$("#prog").classList.add("hidden");cargar()};
}

(async()=>{
  const e=await api("/api/estado");
  S.origen=e.origen;S.destino=e.destino;S.libre=e.libre;pintarRutas();
  await cargar();
  const p=await api("/api/progreso");
  if(p.activo||p.terminado)poll();
})();
</script>
</body></html>
"""

if __name__ == "__main__":
    main()
