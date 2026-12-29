#!/usr/bin/env python3
# Backup diario da configuracao da rig (scripts .py e services). NAO inclui .env, tokens nem estados (.json).
# Guarda na rig E manda uma copia por Telegram (conversa privada) para existir fora da rig.
# Arquivo com cara de segredo (token de bot) e deixado de fora e avisado.
# Uso: backup_config.py            -> faz o backup agora
#      backup_config.py --instalar -> cria o timer diario (03:30) e liga
import os, sys, glob, tarfile, time, socket, re, json, uuid, urllib.request
D = os.environ.get("BK_DIR", "/home/user")
B = D + "/backups"
SYS = os.environ.get("BK_SYS", "/etc/systemd/system")
MANTER = 7
PROIBIDO = (".bak", ".bkp", ".b64", ".pyc", ".log", ".json", "token", "senha", "secret", "patch")
SEGREDO = re.compile(r"\d{8,}:[A-Za-z0-9_-]{30,}")   # so token de bot; id de chat sozinho nao da acesso a nada
DEIXADOS = []

def incluir(p):
    n = os.path.basename(p).lower()
    if n.startswith(".env") or os.path.isdir(p):
        return False
    return not any(x in n for x in PROIBIDO)

def lista():
    arqs = [p for p in glob.glob(D + "/*.py") if incluir(p)]
    for p in glob.glob(SYS + "/*.service") + glob.glob(SYS + "/*.timer"):
        try:
            if D in open(p, errors="ignore").read() and incluir(p):
                arqs.append(p)
        except BaseException:
            pass
    return sorted(set(arqs))

def limpo(p):
    try:
        if SEGREDO.search(open(p, errors="ignore").read()):
            DEIXADOS.append(os.path.basename(p))
            return False
    except BaseException:
        return False
    return True


def enviar_arquivo(caminho, legenda):
    """manda o backup como documento no Telegram (conversa privada); sem token (rigs de CPU) = nao faz nada"""
    try:
        sys.path.insert(0, D)
        import notifica
        e = notifica._env()
        tok = e.get("TELEGRAM_TOKEN") or e.get("TG_TOKEN")
        cid = e.get("TELEGRAM_CHAT_ID") or e.get("TG_CHAT")
        if not tok or not cid:
            return False
        b = uuid.uuid4().hex
        corpo = b""
        for k, v in (("chat_id", cid), ("caption", legenda)):
            corpo += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (b, k, v)).encode()
        corpo += ("--%s\r\nContent-Disposition: form-data; name=\"document\"; filename=\"%s\"\r\nContent-Type: application/gzip\r\n\r\n"
                  % (b, os.path.basename(caminho))).encode() + open(caminho, "rb").read() + ("\r\n--%s--\r\n" % b).encode()
        rq = urllib.request.Request("https://api.telegram.org/bot%s/sendDocument" % tok, corpo,
                                    {"Content-Type": "multipart/form-data; boundary=" + b})
        return json.loads(urllib.request.urlopen(rq, timeout=60).read().decode()).get("ok", False)
    except BaseException:
        return False


def avisar(txt):
    try:
        sys.path.insert(0, D)
        import notifica
        notifica.enviar(txt)
    except BaseException:
        pass

def fazer():
    os.makedirs(B, exist_ok=True)
    nome = "%s/config-%s.tar.gz" % (B, time.strftime("%Y%m%d"))
    arqs = [p for p in lista() if limpo(p)]
    with tarfile.open(nome, "w:gz") as t:
        for p in arqs:
            t.add(p, arcname=p.lstrip("/"))
    with tarfile.open(nome) as t:
        n = len(t.getnames())
    kb = os.path.getsize(nome) // 1024
    velhos = sorted(glob.glob(B + "/config-*.tar.gz"))[:-MANTER]
    for v in velhos:
        os.remove(v)
    leg = "\U0001F4BE Backup de %s: %d arquivos, %d KB" % (socket.gethostname(), n, kb)
    fora = enviar_arquivo(nome, leg) if kb < 40000 else False
    if DEIXADOS:
        leg += " | deixei de fora por parecer segredo: " + ", ".join(DEIXADOS[:5])
    if not fora:
        avisar(leg + " (c\u00f3pia fora da rig n\u00e3o enviada)")
    elif DEIXADOS:
        avisar(leg)
    return nome, n, kb

def instalar():
    svc = ("[Unit]\nDescription=Backup diario da configuracao\n\n[Service]\nType=oneshot\n"
           "ExecStart=/usr/bin/python3 %s/backup_config.py\n" % D)
    tim = ("[Unit]\nDescription=Backup diario da configuracao\n\n[Timer]\nOnCalendar=*-*-* 03:30:00\n"
           "Persistent=true\n\n[Install]\nWantedBy=timers.target\n")
    open(SYS + "/backup-config.service", "w").write(svc)
    open(SYS + "/backup-config.timer", "w").write(tim)
    os.system("systemctl daemon-reload && systemctl enable --now backup-config.timer")

if __name__ == "__main__":
    if "--instalar" in sys.argv:
        instalar()
    else:
        print(fazer())
