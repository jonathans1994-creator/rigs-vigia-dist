#!/usr/bin/env python3
# Backup semanal da configuracao da rig (scripts, estados, services). NAO inclui .env nem tokens.
# Uso: backup_config.py            -> faz o backup agora
#      backup_config.py --instalar -> cria o timer semanal (domingo 03:30) e liga
import os, sys, glob, tarfile, time, socket
D = os.environ.get("BK_DIR", "/home/user")
B = D + "/backups"
SYS = os.environ.get("BK_SYS", "/etc/systemd/system")
MANTER = 4
PROIBIDO = (".bak", ".bkp", ".b64", ".pyc", ".log", ".jsonl", "token", "senha", "secret", "patch")

def incluir(p):
    n = os.path.basename(p).lower()
    if n.startswith(".env") or os.path.isdir(p):
        return False
    return not any(x in n for x in PROIBIDO)

def lista():
    arqs = [p for p in glob.glob(D + "/*.py") + glob.glob(D + "/*.json") if incluir(p)]
    for p in glob.glob(SYS + "/*.service") + glob.glob(SYS + "/*.timer"):
        try:
            if D in open(p, errors="ignore").read() and incluir(p):
                arqs.append(p)
        except BaseException:
            pass
    return sorted(set(arqs))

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
    arqs = lista()
    with tarfile.open(nome, "w:gz") as t:
        for p in arqs:
            t.add(p, arcname=p.lstrip("/"))
    with tarfile.open(nome) as t:
        n = len(t.getnames())
    kb = os.path.getsize(nome) // 1024
    velhos = sorted(glob.glob(B + "/config-*.tar.gz"))[:-MANTER]
    for v in velhos:
        os.remove(v)
    avisar("\U0001F4BE Backup semanal de %s: %d arquivos, %d KB (guardo os \u00faltimos %d)." % (socket.gethostname(), n, kb, MANTER))
    return nome, n, kb

def instalar():
    svc = ("[Unit]\nDescription=Backup semanal da configuracao\n\n[Service]\nType=oneshot\n"
           "ExecStart=/usr/bin/python3 %s/backup_config.py\n" % D)
    tim = ("[Unit]\nDescription=Backup semanal da configuracao\n\n[Timer]\nOnCalendar=Sun *-*-* 03:30:00\n"
           "Persistent=true\n\n[Install]\nWantedBy=timers.target\n")
    open(SYS + "/backup-config.service", "w").write(svc)
    open(SYS + "/backup-config.timer", "w").write(tim)
    os.system("systemctl daemon-reload && systemctl enable --now backup-config.timer")

if __name__ == "__main__":
    if "--instalar" in sys.argv:
        instalar()
    else:
        print(fazer())
