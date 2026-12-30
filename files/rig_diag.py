#!/usr/bin/env python3
# Diagnostico SOMENTE LEITURA da rig. Comandos fixos (nenhum vem do GitHub), saida mascarada, manda ao Telegram via notifica.
# Nunca mostra carteira, senha, token, hash de farm nem o conteudo do rig.conf/wallet.conf (so chaves MINER* e *_ALGO).
#   rig_diag.py        resumo CURTO ao Telegram   rig_diag.py --completo  relatorio detalhado   rig_diag.py --dry   so imprime
import glob, os, re, shutil, socket, subprocess, sys, time, json

def _vc(t):   # v79: ponto decimal vira virgula (so numeros soltos; nao mexe em versoes, IPs, arquivos)
    return re.sub(r"(?<![\w./:-])(\d+)\.(\d+)(?![\w.:/-])", r"\1,\2", t)
sys.path.insert(0, "/home/user")
LOCK = "/tmp/rig_diag.lock"

SENS = r"(passwd|password|pass|pwd|secret|token|api[_-]?key|rig_id|farm_hash|hash_id|wallet|address|user|login|key)"

def mask(s):
    s = re.sub(r'(?i)(["\']?' + SENS + r'["\']?\s*[:=]\s*)(["\']?)[^"\'\s,}]+', r"\1\3<oculto>", str(s))
    s = re.sub(r"\d{8,}:[A-Za-z0-9_-]{30,}", "<tok>", s)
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
    for x in ar[-3:]:   # so o tipo do erro, sem o conteudo da linha (que pode ter credenciais)
        k = re.search(r"(bad response|timeout|refused|resolve|error|fail)", x, re.I)
        L.append("  hive-agent: erro do tipo '%s'" % (k.group(1).lower() if k else "?"))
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
    return _vc(mask("\n".join(L)))[:3800]

def _stat():
    """(algo, hashrate texto, aceitos) do last_stat.json do Hive; so leitura."""
    try:
        if time.time() - os.path.getmtime("/run/hive/last_stat.json") > 600:
            return None
        d = json.load(open("/run/hive/last_stat.json"))
        m = (d.get("params", d) or {}).get("miner_stats") or {}
        hs = m.get("hs") or []
        tot = sum(float(x) for x in hs if isinstance(x, (int, float))) if isinstance(hs, list) else float(hs or 0)
        un = str(m.get("hs_units") or "")
        ar = m.get("ar") or [0, 0]
        return str(m.get("algo") or "?"), tot, un, int(ar[0] or 0)
    except Exception:
        return None

def _fmt_hash(tot, un):
    u = {"khs": 1e3, "mhs": 1e6, "ghs": 1e9, "hs": 1.0}.get(un, 1.0)
    h = tot * (u if un else 1.0)
    for lim, nome in ((1e9, "GH/s"), (1e6, "MH/s"), (1e3, "kH/s")):
        if h >= lim:
            return "%.2f %s" % (h / lim, nome)
    return "%.0f H/s" % h

def curto():
    """Resumo curto e visual (o padrao). O detalhado continua em coletar() (--completo)."""
    host = socket.gethostname()
    avisos, graves = [], []
    st = _stat()
    rod = run(["sh", "-c", "pgrep -c -f 'xmrig|SRBMiner|fckhash|wildrig|fl4shminer|lolMiner|t-rex|bzminer' || true"])
    if st is None or rod in ("", "0"):
        graves.append("Minerador sem leitura ou parado")
        mine = "\u26cf sem leitura"
    else:
        mine = "\u26cf %s \u00b7 %s \u00b7 %d aceitos" % (st[0], _fmt_hash(st[1], st[2]), st[3])
        if st[1] <= 0:
            graves.append("Hashrate zerado")
    du = shutil.disk_usage("/")
    pct = 100 * du.used // du.total
    livre = du.free / 1e9
    disco = "\U0001F4BE Disco %d%% (%.1f GB livres)" % (pct, livre)
    if pct >= 95 or livre < 1:
        graves.append("Disco quase cheio")
    elif pct >= 85 or livre < 2.5:
        avisos.append("Disco ficando cheio")
    fl = [x.split()[0] for x in run(["systemctl", "--failed", "--no-legend", "--plain"]).splitlines() if x.split()]
    ignorar = ("networkd-dispatcher.service", "wpa_supplicant@wlan0.service")
    fl2 = [f for f in fl if f not in ignorar]
    if fl2:
        avisos.append("Servi\u00e7o com falha: " + ", ".join(f.replace(".service", "") for f in fl2[:3]))
    vig = [s for s in ("vigia-cpu", "vigia-extra") if run(["systemctl", "show", "-p", "LoadState", "--value", s]) == "loaded"]
    if any(run(["systemctl", "is-active", s]) != "active" for s in vig):
        graves.append("Vigia parado")
    temp = ""
    if shutil.which("nvidia-smi"):
        t = [int(x) for x in run(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"], 20).split() if x.isdigit()]
        if t:
            temp = "\U0001F321 GPU at\u00e9 %d \u00b0C" % max(t)
            if max(t) >= 85:
                avisos.append("GPU quente")
    try:
        with open("/var/log/hive-agent.log", "rb") as f:
            f.seek(0, 2); n = f.tell(); f.seek(max(0, n - 20000))
            nerr = f.read().decode("utf-8", "replace").count("ERROR SENDING STATS")
    except Exception:
        nerr = 0
    hive = "\U0001F310 Hive: " + ("conectado" if nerr < 3 else "sem conex\u00e3o com os servidores (a rig segue minerando)")
    if nerr >= 3:
        avisos.append("Hive fora do alcance")
    ic = "\U0001F534" if graves else ("\U0001F7E1" if avisos else "\U0001F7E2")
    tit = "Precisa de aten\u00e7\u00e3o" if graves else ("Aten\u00e7\u00e3o" if avisos else "Tudo certo")
    L = ["%s %s \u00b7 %s" % (ic, host, tit), mine, disco] + ([temp] if temp else []) + [hive]
    for x in graves:
        L.append("\U0001F6A8 " + x)
    for x in avisos:
        L.append("\u26a0\ufe0f " + x)
    L.append("\U0001F551 %s" % time.strftime("%d/%m %H:%M"))
    return _vc(mask("\n".join(L)))[:900]

def main(argv):
    try:
        if os.path.exists(LOCK) and time.time() - os.path.getmtime(LOCK) < 300:
            return 0
        open(LOCK, "w").write(str(os.getpid()))
    except Exception:
        pass
    txt = coletar() if "--completo" in argv else curto()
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
