#!/usr/bin/env python3
# Diagnostico SOMENTE LEITURA da rig. Comandos fixos (nenhum vem do GitHub), saida mascarada, manda ao Telegram via notifica.
# Nunca mostra carteira, senha, token, hash de farm nem o conteudo do rig.conf/wallet.conf (so chaves MINER* e *_ALGO).
#   rig_diag.py        manda ao Telegram        rig_diag.py --dry   so imprime
import glob, os, re, shutil, socket, subprocess, sys, time, json
sys.path.insert(0, "/home/user")
LOCK = "/tmp/rig_diag.lock"

def mask(s):
    s = re.sub(r"\d{8,}:[A-Za-z0-9_-]{30,}", "<tok>", str(s))
    s = re.sub(r"-100\d{6,}", "<chat>", s)
    return re.sub(r"[A-Za-z0-9_:.+=/\-]{28,}", lambda m: m.group(0) if re.search(r"\.(service|timer|socket|mount)$", m.group(0)) and re.fullmatch(r"[a-z0-9@_.-]+", m.group(0)) else "<x>", s)

def run(cmd, t=15):
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=t)
        return (r.stdout or "").strip()
    except Exception:
        return ""

def lerarq(p, n=4000):
    try:
        return open(p, errors="replace").read(n)
    except Exception:
        return ""

def cauda(p, n=6000):
    try:
        with open(p, "rb") as f:
            f.seek(0, 2); sz = f.tell(); f.seek(max(0, sz - n))
            return f.read().decode("utf-8", "replace")
    except Exception:
        return ""

def coletar():
    L = []
    host = socket.gethostname()
    up = float(lerarq("/proc/uptime").split()[0] or 0) if lerarq("/proc/uptime") else 0
    mem = {k: int(v.split()[0]) for k, v in (l.split(":", 1) for l in lerarq("/proc/meminfo", 3000).splitlines() if ":" in l)}
    du = shutil.disk_usage("/")
    L.append("\U0001FA7A Diagn\u00f3stico %s \u00b7 %s" % (host, time.strftime("%d/%m %H:%M")))
    L.append("ligada h\u00e1 %dd%02dh \u00b7 carga %s \u00b7 RAM livre %.1f GB \u00b7 disco %d%% usado (%.1f GB livres)" % (
        up // 86400, up % 86400 // 3600, " ".join(lerarq("/proc/loadavg").split()[:3]), mem.get("MemAvailable", 0) / 1048576.0,
        100 * du.used // du.total, du.free / 1e9))
    role = lerarq("/home/user/rig_role", 40).strip() or "?"
    try:
        est = json.load(open("/home/user/upd_estado.json"))
    except Exception:
        est = {}
    L.append("papel %s \u00b7 pacote %s (%s)" % (role, est.get("versao", "?"), est.get("quando", "?")))
    # so chaves de miner e algoritmos
    rc = lerarq("/hive-config/rig.conf", 20000)
    ms = re.findall(r"^(MINER\d*)=\"?([A-Za-z0-9_.-]*)\"?\s*$", rc, re.M)
    L.append("mineradores: " + (", ".join("%s=%s" % m for m in ms if m[1]) or "?"))
    wc = lerarq("/hive-config/wallet.conf", 60000)
    al = re.findall(r"^([A-Z0-9_]*_ALGO\d?)=\"?([A-Za-z0-9_./-]*)\"?\s*$", wc, re.M)
    if al:
        L.append("algoritmos: " + ", ".join("%s=%s" % a for a in al if a[1]))
    ps = run(["ps", "-eo", "comm,pcpu", "--sort=-pcpu"]).splitlines()[1:7]
    L.append("top CPU: " + ", ".join(" ".join(x.split()) for x in ps))
    if shutil.which("nvidia-smi"):
        g = run(["nvidia-smi", "--query-gpu=name,temperature.gpu,power.draw,utilization.gpu", "--format=csv,noheader"], 20).splitlines()
        for x in g[:8]:
            L.append("GPU " + x.strip())
        xid = run(["sh", "-c", "dmesg 2>/dev/null | grep -c 'NVRM: Xid'"])
        if xid and xid != "0":
            L.append("\u26a0\ufe0f erros Xid no kernel: %s" % xid)
    svs = []
    for s in ("vigia-cpu", "vigia-extra", "vigia-memtemp", "vigia-rejeitos", "vigia-tomada", "vigia-versoes.timer", "rigs-update.timer",
              "central-bot", "hub-rig3", "backup-scripts.timer", "autofan", "hivex"):
        if run(["systemctl", "show", "-p", "LoadState", "--value", s]) == "loaded":
            svs.append("%s %s" % (s, run(["systemctl", "is-active", s])))
    if svs:
        L.append("servi\u00e7os: " + " \u00b7 ".join(svs))
    fl = run(["systemctl", "--failed", "--no-legend", "--plain"]).splitlines()
    if fl:
        L.append("\u26a0\ufe0f falhando: " + ", ".join(x.split()[0] for x in fl[:5]))
    # agente do Hive: so leitura (ultimas linhas que nao sao "OK", e se os servidores do Hive respondem daqui)
    ag = cauda("/var/log/hive-agent.log", 20000).splitlines()
    ag = [x for x in ag if "\"command\":\"OK\"" not in x]
    ar = [x for x in ag if re.search(r"error|fail|bad response|timeout|refused|resolve", x, re.I)]
    ts = [x for x in cauda("/var/log/hive-agent.log", 3000).splitlines() if x.strip()]
    L.append("agente Hive: %s \u00b7 %d linhas de erro nas \u00faltimas ~20 KB" % (
        run(["systemctl", "is-active", "hive"]) or run(["systemctl", "is-active", "hive-agent"]) or "?", len(ar)))
    for x in ar[-3:]:
        L.append("  hive-agent: " + mask(x)[:150])
    if ts:
        L.append("  \u00faltima linha do agente: " + mask(ts[-1])[:110])
    for h in ("api.hiveos.farm", "paris.hiveos.farm", "amster.hiveos.farm"):
        code = run(["curl", "-s", "-o", "/dev/null", "-m", "8", "-w", "%{http_code}", "http://" + h + "/"], 12)
        L.append("  rede Hive %s: HTTP %s" % (h.split(".")[0], code or "sem resposta"))
    L.append("  internet geral: HTTP %s" % (run(["curl", "-s", "-o", "/dev/null", "-m", "8", "-w", "%{http_code}", "https://github.com/"], 12) or "sem resposta"))
    logs = sorted(glob.glob("/var/log/miner/*/*.log"), key=lambda p: -os.path.getmtime(p) if os.path.exists(p) else 0)[:4]
    for p in logs:
        if time.time() - os.path.getmtime(p) > 3600:
            continue
        t = cauda(p).splitlines()
        ult = mask(t[-1])[:110] if t else ""
        er = sum(1 for x in t if re.search(r"error|fail|reject|timeout", x, re.I))
        L.append("log %s: %d linhas com erro/rejeito nas \u00faltimas ~50 \u00b7 \u00faltima: %s" % (os.path.basename(p), er, ult))
    return mask("\n".join(L))[:3800]

def main(argv):
    try:
        if os.path.exists(LOCK) and time.time() - os.path.getmtime(LOCK) < 300:
            return 0
        open(LOCK, "w").write(str(os.getpid()))
    except Exception:
        pass
    txt = coletar()
    if "--dry" in argv:
        print(txt); return 0
    try:
        import notifica
        notifica.enviar(txt)
    except Exception as e:
        print("sem envio: %s" % type(e).__name__)
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
