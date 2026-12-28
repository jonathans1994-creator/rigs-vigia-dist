#!/usr/bin/env python3
"""Porteiro de versoes: olha o feed publico do GitHub (nao gasta o limite da API)
e so deixa o vigia/atualizador rodar quando saiu versao nova (ou a cada FORCAR_H horas).

Uso (systemd):
  ExecCondition=/usr/bin/python3 /home/user/feed_gate.py checar --nome N --repos a/b,c/d
  ExecStartPost=/usr/bin/python3 /home/user/feed_gate.py confirmar --nome N
Instalar:
  python3 feed_gate.py instalar --svc SERVICO --nome N --repos a/b,c/d --min 7
  python3 feed_gate.py perfil --perfil rig1|rig2|rig3|bancada|cpu --min 7   (cria servico+timer do vigia e liga o porteiro)

Codigos de saida do 'checar': 0 = pode rodar; 1 = pular (sem novidade).
Sem segredos: so le URLs publicas do GitHub.
"""
import argparse, json, os, re, sys, time, urllib.request

HOME = "/home/user"
FORCAR_H = 6          # roda de qualquer jeito a cada 6 h (rede de seguranca)
MIN_COTA = 12         # se sobrarem menos consultas da API que isso, espera o proximo ciclo
TAGS = 3              # quantas versoes do topo do feed comparar
RE_TAG = re.compile(r'<link[^>]+href="https://github\.com/([^"]+)/releases/tag/([^"]+)"')


def arq(nome, suf):
    return os.path.join(HOME, ".feed_gate_%s.%s" % (nome, suf))


def ler(p):
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return {}


def gravar(p, d):
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f)
    os.replace(tmp, p)


def feed(repo):
    req = urllib.request.Request("https://github.com/%s/releases.atom" % repo,
                                 headers={"User-Agent": "feed-gate/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        txt = r.read().decode("utf-8", "replace")
    tags = []
    for m in RE_TAG.finditer(txt):
        if m.group(1).lower() == repo.lower() and m.group(2) not in tags:
            tags.append(m.group(2))
    if not tags:
        raise ValueError("feed sem versoes")
    return tags[:TAGS]


def cota():
    """Consultas restantes da API neste IP (a chamada /rate_limit nao gasta nada). None = nao sei."""
    try:
        req = urllib.request.Request("https://api.github.com/rate_limit",
                                     headers={"User-Agent": "feed-gate/1.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return int(json.load(r)["rate"]["remaining"])
    except Exception:
        return None


def avisar_cota(nome, c):
    """Avisa no Telegram (no maximo 1x a cada 12 h por servico) que a cota da API do GitHub deste IP esta baixa."""
    try:
        p = arq(nome, "cota_av")
        if time.time() - ler(p).get("t", 0) < 12 * 3600:
            return
        gravar(p, {"t": time.time()})
        sys.path.insert(0, HOME)
        import notifica
        notifica.enviar("\u26a0\ufe0f Cota da API do GitHub baixa neste IP (%d restantes). As atualiza\u00e7\u00f5es de vers\u00e3o esperam o pr\u00f3ximo ciclo; nada quebrou." % c)
    except Exception:
        pass


def checar(a):
    repos = [r for r in a.repos.split(",") if r]
    visto = ler(arq(a.nome, "visto"))
    atual, falhas = {}, 0
    for r in repos:
        try:
            atual[r] = feed(r)
        except Exception:
            falhas += 1
            if r in visto.get("tags", {}):
                atual[r] = visto["tags"][r]     # sem rede para este: nao conta como novidade
    ultima = visto.get("ultima_exec", 0)
    forcar = (time.time() - ultima) > FORCAR_H * 3600
    novo = [r for r in repos if r in atual and atual[r] != visto.get("tags", {}).get(r)]
    flags = [p for p in a.flags.split(",") if p and os.path.exists(p)]
    if novo or forcar or flags or not visto:
        c = cota()
        if c is not None and c < 15:
            avisar_cota(a.nome, c)
        if c is not None and c < MIN_COTA:
            print("feed_gate: limite da API baixo (%d), espero o proximo ciclo" % c)
            return 1
        gravar(arq(a.nome, "pend"), {"tags": atual, "t": time.time()})
        print("feed_gate: roda (novas=%s forcar=%s flags=%d)" % (",".join(novo) or "-", forcar, len(flags)))
        return 0
    print("feed_gate: sem novidade em %d repos (falhas de feed: %d)" % (len(repos), falhas))
    return 1


def confirmar(a):
    pend = ler(arq(a.nome, "pend"))
    if pend:
        gravar(arq(a.nome, "visto"), {"tags": pend.get("tags", {}), "ultima_exec": time.time()})
        try:
            os.remove(arq(a.nome, "pend"))
        except OSError:
            pass
    return 0


def instalar(a):
    svc = a.svc
    d = "/etc/systemd/system/%s.service.d" % svc
    os.makedirs(d, exist_ok=True)
    me = os.path.abspath(__file__)
    flags = (" --flags " + a.flags) if a.flags else ""
    with open(d + "/gate.conf", "w") as f:
        f.write("[Service]\nExecCondition=/usr/bin/python3 %s checar --nome %s --repos %s%s\n"
                "ExecStartPost=/usr/bin/python3 %s confirmar --nome %s\n"
                % (me, a.nome, a.repos, flags, me, a.nome))
    td = "/etc/systemd/system/%s.timer.d" % svc
    os.makedirs(td, exist_ok=True)
    m2 = (a.min + 30) % 60
    ms = ",".join("%02d" % x for x in sorted((a.min % 60, m2)))
    with open(td + "/ovr.conf", "w") as f:
        f.write("[Timer]\nOnCalendar=\nOnCalendar=*-*-* *:%s:00\n" % ms)
    os.system("systemctl daemon-reload && systemctl restart %s.timer" % svc)
    print("instalado:", svc, "minutos", ms)
    return 0


REPOS_PERFIL = {
    "rig1": "ocminer/keryx-miner-supr,Fl4sh9174/Fl4shMiner,fearke85/fckhash-miner,xmrig/xmrig,doktor83/SRBMiner-Multi",
    "rig2": "ocminer/keryx-miner-supr,Fl4sh9174/Fl4shMiner,fearke85/fckhash-miner,xmrig/xmrig,doktor83/SRBMiner-Multi",
    "rig3": "andru-kun/wildrig-ng,xmrig/xmrig",
    "bancada": "doktor83/SRBMiner-Multi,xmrig/xmrig",
    "cpu": "xmrig/xmrig",
}


def perfil(a):
    """Cria (se nao existir) o servico+timer do vigia de versoes para um perfil e liga o porteiro."""
    if a.perfil not in REPOS_PERFIL:
        print("perfil desconhecido:", a.perfil)
        return 2
    svc = "vigia-versoes"
    u = "/etc/systemd/system/%s.service" % svc
    if not os.path.exists(u):
        with open(u, "w") as f:
            f.write("[Unit]\nDescription=Vigia de versoes dos mineradores\n\n[Service]\nType=oneshot\n"
                    "TimeoutStartSec=3600\nEnvironmentFile=-/home/user/.env\nWorkingDirectory=/home/user\n"
                    "ExecStart=/usr/bin/python3 /home/user/vigia_versoes.py --perfil %s\n" % a.perfil)
    t = "/etc/systemd/system/%s.timer" % svc
    if not os.path.exists(t):
        with open(t, "w") as f:
            f.write("[Unit]\nDescription=Vigia de versoes\n\n[Timer]\nOnCalendar=*-*-* *:%02d,%02d:00\n"
                    "Persistent=true\n\n[Install]\nWantedBy=timers.target\n" % (a.min % 60, (a.min + 30) % 60))
    a.svc, a.nome, a.repos, a.flags = svc, "vigia", REPOS_PERFIL[a.perfil], ""
    instalar(a)
    os.system("systemctl enable --now %s.timer >/dev/null 2>&1" % svc)
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["checar", "confirmar", "instalar", "perfil"])
    p.add_argument("--perfil", default="")
    p.add_argument("--nome", default="vigia")
    p.add_argument("--repos", default="")
    p.add_argument("--flags", default="")
    p.add_argument("--svc", default="")
    p.add_argument("--min", type=int, default=7)
    a = p.parse_args()
    try:
        sys.exit({"checar": checar, "confirmar": confirmar, "instalar": instalar, "perfil": perfil}[a.cmd](a))
    except SystemExit:
        raise
    except Exception as e:
        print("feed_gate: erro inesperado (%s), deixo rodar" % type(e).__name__)
        sys.exit(0 if a.cmd != "confirmar" else 0)


if __name__ == "__main__":
    main()
