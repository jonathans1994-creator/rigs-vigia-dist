#!/usr/bin/env python3
# Copia dos scripts da rig (SEM segredos) enviada como arquivo ao Telegram do dono. Nao inclui .env, wallet.conf, rig.conf.
import os, re, io, sys, glob, time, socket, tarfile, json, uuid, urllib.request
H = os.environ.get("BK_HOME", "/home/user"); UNITS = os.environ.get("BK_UNITS", "/etc/systemd/system")
RUIM = re.compile(r"(patch|\.bak|bkp|\.b64|\.tmp|^p\d|inst_|__pycache__)")
SEG = re.compile(r"\d{8,}:[A-Za-z0-9_-]{30,}|-100\d{6,}|[A-Za-z0-9+/_=-]{36,}")
def lerenv():
    d = {}
    try:
        for l in open(H + "/.env"):
            if "=" in l and not l.lstrip().startswith("#"):
                k, v = l.strip().split("=", 1); d[k.strip()] = v.strip().strip("'\"")
    except Exception: pass
    return d
def arquivos():
    fs = [f for f in glob.glob(H + "/*.py") + glob.glob(H + "/*.sh") if not RUIM.search(os.path.basename(f))]
    fs += [f for f in glob.glob(UNITS + "/*.service") + glob.glob(UNITS + "/*.timer") if not RUIM.search(os.path.basename(f))
           and os.path.getsize(f) < 20000]
    return sorted(set(fs))
def montar():
    buf = io.BytesIO(); n = 0; red = 0
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for f in arquivos():
            try: t = open(f, errors="replace").read()
            except Exception: continue
            t2, k = SEG.subn("<REDIGIDO>", t); red += k
            b = t2.encode(); ti = tarfile.TarInfo(socket.gethostname() + "/" + os.path.basename(f)); ti.size = len(b); ti.mtime = int(os.path.getmtime(f)); ti.mode = 0o644
            tf.addfile(ti, io.BytesIO(b)); n += 1
    return buf.getvalue(), n, red
def enviar(dados, nome, legenda, tok, chat):
    b = uuid.uuid4().hex
    corpo = b""
    for k, v in (("chat_id", chat), ("caption", legenda), ("disable_notification", "true")):
        corpo += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (b, k, v)).encode()
    corpo += ("--%s\r\nContent-Disposition: form-data; name=\"document\"; filename=\"%s\"\r\nContent-Type: application/gzip\r\n\r\n" % (b, nome)).encode() + dados + ("\r\n--%s--\r\n" % b).encode()
    r = urllib.request.Request("https://api.telegram.org/bot%s/sendDocument" % tok, corpo, {"Content-Type": "multipart/form-data; boundary=" + b})
    return json.loads(urllib.request.urlopen(r, timeout=60).read().decode()).get("ok")
if __name__ == "__main__":
    dados, n, red = montar(); nome = "scripts_%s_%s.tar.gz" % (socket.gethostname(), time.strftime("%Y%m%d"))
    if os.environ.get("BK_DRY"): open("/tmp/" + nome, "wb").write(dados); print("dry", n, "arquivos", red, "trechos redigidos", len(dados), "bytes"); sys.exit(0)
    e = lerenv(); tok = e.get("CENTRAL_TOKEN") or e.get("TELEGRAM_TOKEN") or e.get("TG_TOKEN")
    try: chat = open(H + "/cpu_chat_id.txt").read().strip()
    except Exception: chat = e.get("TELEGRAM_CHAT_ID", "") or e.get("TG_CHAT", "")
    if not tok or not chat: print("sem token/chat; nada enviado"); sys.exit(1)
    ok = enviar(dados, nome, "Cópia dos scripts de %s: %d arquivos, %d trechos sensíveis removidos. Sem senhas, tokens ou carteiras." % (socket.gethostname(), n, red), tok, chat)
    print("enviado" if ok else "falhou"); sys.exit(0 if ok else 1)
