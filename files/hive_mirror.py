#!/usr/bin/env python3
# Troca de servidor (espelho) do Hive quando o servidor atual cai, e volta ao padrao quando ele volta.
# Nao mexe em minerador, flight sheet nem overclock: so a linha HIVE_HOST_URL do rig.conf (com copia de seguranca)
# e reinicia SO o agente do Hive. Nunca imprime o rig.conf. So aceita enderecos da lista fixa abaixo.
# ATIVO = False -> modo ensaio: so avisa no Telegram o que faria. (Ligado em 28/12 14:55 apos teste manual na Rig 1.)
import json, os, re, shutil, subprocess, sys, time
sys.path.insert(0, "/home/user")
ATIVO = True
CONF = os.environ.get("HM_CONF", "/hive-config/rig.conf")
EST = os.environ.get("HM_EST", "/home/user/hive_mirror.json")
BAKD = os.environ.get("HM_BAK", "/home/user/hive_mirror_bak")
AGLOG = os.environ.get("HM_AGLOG", "/var/log/hive-agent.log")
# ordem de preferencia dos espelhos (o primeiro e o padrao do Hive)
ESPELHOS = ["http://api.hiveos.farm", "http://paris.hiveos.farm", "http://amster.hiveos.farm", "http://helsinki.hiveos.farm"]
# enderecos que a rig pode ter hoje (alem dos reservas acima); a rig sai deles para o padrao quando o padrao esta bem
CONHECIDOS = ESPELHOS + ["http://api2msk.hiveos.farm", "https://api2msk.hiveos.farm", "https://api.hiveos.farm"]
INTERVALO = 120          # segundos entre checagens
FALHAS = 4               # checagens seguidas ruins (~8 min) antes de trocar
VOLTA_OK = 5             # checagens seguidas boas do padrao (~10 min) antes de voltar
ESPERA_TROCA = 900       # minimo entre duas trocas
MAX_DIA = 4
RE_URL = re.compile(r'^(\s*HIVE_HOST_URL\s*=\s*)(["\']?)([^"\'\s#]+)(["\']?)(.*)$', re.M)

def enviar(msg):
    try:
        import notifica
        notifica.enviar(msg)
    except Exception as e:
        print("sem envio:", type(e).__name__, msg)

def sh(cmd, t=20):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, stdin=subprocess.DEVNULL)
        return r.returncode, (r.stdout or "")
    except Exception:
        return 99, ""

def url_atual():
    try:
        m = RE_URL.search(open(CONF).read())
        return m.group(3).rstrip("/") if m else None
    except Exception:
        return None

def descrever_url():
    """Texto seguro para o aviso: so mostra o endereco se for do proprio hiveos.farm (nada secreto)."""
    try:
        txt = open(CONF).read()
    except Exception:
        return "nao consegui ler o rig.conf."
    m = RE_URL.search(txt)
    if not m:
        return "nao achei a chave HIVE_HOST_URL no rig.conf."
    v = m.group(3).rstrip("/")
    if re.fullmatch(r"https?://[a-z0-9.-]+\.hiveos\.farm", v):
        return "o endereco atual e %s (fora da minha lista)." % v
    return "o endereco atual nao e do hiveos.farm."

def probe(url):
    """Pergunta ao servidor como o monitor do Hive: uma rig falsa. Servidor vivo responde 'Worker not found' (ou JSON de erro) rapido."""
    corpo = json.dumps({"method": "stats", "params": {"v": 2, "rig_id": "0", "passwd": "x"}})
    rc, out = sh(["curl", "-s", "-m", "10", "-o", "-", "-w", "\n%{http_code}", "-H", "Content-Type: application/json",
                  "-d", corpo, url.rstrip("/") + "/worker/api"], 14)
    if rc != 0:
        return False
    corpo_r, _, cod = out.rpartition("\n")
    return cod.strip() in ("200", "400", "401", "403", "404") and len(corpo_r.strip()) > 0 and not corpo_r.lstrip().startswith("<")

def internet_ok():
    rc, out = sh(["curl", "-s", "-m", "8", "-o", "/dev/null", "-w", "%{http_code}", "https://github.com"], 12)
    return out.strip().startswith(("2", "3"))

def erros_agente():
    """Quantos 'ERROR SENDING STATS' nas ultimas ~20 KB do log do agente (so conta, nao copia)."""
    try:
        with open(AGLOG, "rb") as f:
            f.seek(0, 2); n = f.tell(); f.seek(max(0, n - 20000))
            return f.read().decode("utf-8", "replace").count("ERROR SENDING STATS")
    except Exception:
        return 0

def carregar():
    try:
        return json.load(open(EST))
    except Exception:
        return {}

def salvar(e):
    tmp = EST + ".tmp"
    json.dump(e, open(tmp, "w")); os.replace(tmp, EST)

def aplicar(novo):
    """Troca o valor de HIVE_HOST_URL (com copia) e reinicia o agente. Devolve True se a linha ficou certa."""
    txt = open(CONF).read()
    m = RE_URL.search(txt)
    if not m or m.group(3).rstrip("/") not in CONHECIDOS or novo not in ESPELHOS:
        return False
    os.makedirs(BAKD, mode=0o700, exist_ok=True)
    cp = os.path.join(BAKD, "rig.conf." + time.strftime("%Y%m%d_%H%M%S"))
    shutil.copy2(CONF, cp); os.chmod(cp, 0o600)
    for velho in sorted(os.listdir(BAKD))[:-5]:
        try: os.remove(os.path.join(BAKD, velho))
        except OSError: pass
    novo_txt = txt[:m.start()] + m.group(1) + m.group(2) + novo + m.group(4) + m.group(5) + txt[m.end():]
    tmp = CONF + ".hm.tmp"
    open(tmp, "w").write(novo_txt); shutil.copymode(CONF, tmp)
    os.replace(tmp, CONF)
    if url_atual() != novo:
        shutil.copy2(cp, CONF); return False
    reiniciar_agente()
    return True

def reiniciar_agente():
    if shutil.which("agent-screen"):
        sh(["agent-screen", "restart"], 60)
    else:
        rc, _ = sh(["systemctl", "restart", "hive"], 60)
        if rc != 0:
            sh(["systemctl", "restart", "hive-agent"], 60)

def nome(u):
    return (u or "?").replace("http://", "").replace("https://", "").split(".")[0]

def passo(agora=None):
    agora = agora or time.time()
    e = carregar()
    if agora - e.get("ult", 0) < INTERVALO:
        return
    e["ult"] = agora
    atual = url_atual()
    rig = os.uname().nodename
    if atual is None or atual not in CONHECIDOS:
        if not e.get("avisou_chave2"):
            e["avisou_chave2"] = 1
            enviar("\u2139\ufe0f Troca de servidor do Hive: %s Fico parado, sem mexer." % descrever_url())
        salvar(e); return
    if e.get("dia") != time.strftime("%Y%m%d"):
        e["dia"] = time.strftime("%Y%m%d"); e["trocas_dia"] = 0
    padrao = ESPELHOS[0]
    ok_atual = probe(atual)
    if atual == padrao:
        e["ruins"] = 0 if ok_atual else e.get("ruins", 0) + 1
        e["boas_padrao"] = 0
        if e["ruins"] >= FALHAS and erros_agente() >= 3 and internet_ok() \
                and agora - e.get("ult_troca", 0) > ESPERA_TROCA and e.get("trocas_dia", 0) < MAX_DIA:
            for alt in ESPELHOS[1:]:
                if probe(alt):
                    if not ATIVO:
                        if agora - e.get("ult_ensaio", 0) > 3600:
                            e["ult_ensaio"] = agora
                            enviar("\U0001F9EA Hive fora do ar para esta rig. Modo ensaio: eu trocaria o servidor para %s (n\u00e3o troquei)." % nome(alt))
                    elif aplicar(alt):
                        e.update(ult_troca=agora, trocas_dia=e.get("trocas_dia", 0) + 1, ruins=0)
                        enviar("\U0001F501 Hive fora do ar. Troquei o servidor desta rig para %s e reiniciei s\u00f3 o agente (minerador n\u00e3o foi tocado). Volto ao padr\u00e3o quando ele responder." % nome(alt))
                    else:
                        enviar("\u26A0\ufe0f Tentei trocar o servidor do Hive para %s e n\u00e3o consegui; deixei como estava." % nome(alt))
                    break
            else:
                if agora - e.get("ult_sem", 0) > 3600:
                    e["ult_sem"] = agora
                    enviar("\u26A0\ufe0f Hive fora do ar e nenhum servidor reserva respondeu. As rigs seguem minerando; sigo testando.")
    else:
        # estamos num reserva: volta quando o padrao responder de forma estavel (ou se o reserva cair, tenta outro)
        if probe(padrao):
            e["boas_padrao"] = e.get("boas_padrao", 0) + 1
        else:
            e["boas_padrao"] = 0
        if e["boas_padrao"] >= VOLTA_OK and agora - e.get("ult_troca", 0) > ESPERA_TROCA:
            if ATIVO and aplicar(padrao):
                e.update(ult_troca=agora, boas_padrao=0, ruins=0)
                enviar("\u2705 Hive voltou. Servidor desta rig devolvido ao padr\u00e3o (api).")
        elif not ok_atual and e.get("boas_padrao", 0) == 0 and agora - e.get("ult_troca", 0) > ESPERA_TROCA and ATIVO:
            for alt in ESPELHOS[1:]:
                if alt != atual and probe(alt):
                    if aplicar(alt):
                        e.update(ult_troca=agora)
                        enviar("\U0001F501 O servidor reserva tamb\u00e9m caiu. Troquei para %s." % nome(alt))
                    break
    salvar(e)

if __name__ == "__main__":
    passo()
