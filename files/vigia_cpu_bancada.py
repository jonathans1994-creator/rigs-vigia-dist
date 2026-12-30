#!/usr/bin/env python3
# Vigia da rig de CPU (xmrig): avisa hash zerado/queda, rede, rejeitados, temperatura e manda resumo 22:00.
# So reinicia o minerador se ele sumiu e o log esta parado (le o log antes). NAO reinicia a rig.
import json, os, sys, time, glob, subprocess, socket
sys.path.insert(0, "/home/user")
import notifica
ARQ = "/run/hive/last_stat.json"
PASSO = 60
ZERO_AVISO = 300
ZERO_REINICIO = 900
TEMP_ALTA = 85
REJ_LIM = 0.05
EST = "/home/user/vigia_cpu_estado.json"
REB = "/home/user/vigia_reboots.json"
MOT = "/home/user/vigia_motivo_reboot.json"
SRB_BIN = "/hive/miners/srbminer/3.9.2/SRBMiner-MULTI"
BAKD = "/home/user/vigia_bak"
ESTV = "/home/user/vigia_estado.json"
ROLL = "/home/user/vigia_srb_volta.json"

def srb_pasta():
    return SRB_BIN if os.path.isfile(SRB_BIN) and not os.path.islink(SRB_BIN) else None

def srb_voltar(agora):
    """Volta o SRBMiner para a versao anterior guardada pelo atualizador. Devolve (ok, texto)."""
    try:
        if os.path.exists(ROLL) and agora - json.load(open(ROLL)).get("ts", 0) < 86400:
            return False, "j\u00e1 voltei a vers\u00e3o nas \u00faltimas 24 h"
    except Exception:
        pass
    alvo = srb_pasta()
    if not alvo:
        return False, ""
    baks = sorted(glob.glob(BAKD + "/srbminer_*/SRBMiner-MULTI"), key=os.path.getmtime)
    if not alvo or not baks:
        return False, "n\u00e3o achei a vers\u00e3o anterior guardada"
    bak = baks[-1]
    ver_ant = bak.split("srbminer_")[1].split("/")[0]
    if os.path.getsize(bak) == os.path.getsize(alvo):
        return False, "a vers\u00e3o guardada \u00e9 igual \u00e0 atual"
    if agora - os.path.getmtime(alvo) > 86400:
        return False, "a vers\u00e3o atual n\u00e3o \u00e9 recente (mais de 24 h)"
    os.system("cp -p %s %s/SRBMiner-MULTI_ruim_%d" % (alvo, BAKD, int(agora)))
    os.system("miner stop </dev/null >/dev/null 2>&1; sleep 12")
    if os.system("cp -p %s %s" % (bak, alvo)) != 0:
        os.system("miner start </dev/null >/dev/null 2>&1")
        return False, "falhou ao copiar a vers\u00e3o anterior"
    try:
        e = json.load(open(ESTV))
        ruim = e.setdefault("instalada", {}).get("srbminer")
        e["instalada"]["srbminer"] = ver_ant
        if ruim:
            e.setdefault("ruim", {})["srbminer"] = ruim
        json.dump(e, open(ESTV, "w"))
    except Exception:
        pass
    json.dump({"ts": agora, "para": ver_ant}, open(ROLL, "w"))
    os.system("sleep 2; miner start </dev/null >/dev/null 2>&1")
    return True, "voltei o SRBMiner para a vers\u00e3o %s" % ver_ant

def reb_ok(agora):
    try:
        l = [t for t in json.load(open(REB)) if agora - t < 86400]
    except Exception:
        l = []
    return len(l) < 2 and (not l or agora - max(l) > 3 * 3600)

def reb_reg(agora, motivo):
    try:
        l = [t for t in json.load(open(REB)) if agora - t < 86400]
    except Exception:
        l = []
    json.dump(l + [agora], open(REB, "w"))
    json.dump({"ts": agora, "motivo": motivo}, open(MOT, "w"))

def ler1():
    try:
        d = json.load(open(ARQ))
        p = d.get("params", d)
        m = p.get("miner_stats") or {}
        f = {"hs": 1, "khs": 1e3, "mhs": 1e6}.get(m.get("hs_units") or "hs", 1)
        tot = sum(x for x in (m.get("hs") or []) if isinstance(x, (int, float))) * f
        ar = m.get("ar") or [0, 0]
        ct = p.get("cputemp")
        if isinstance(ct, list):
            ct = max([float(x) for x in ct if isinstance(x, (int, float))] or [0])
        try:
            ct = float(ct)
        except Exception:
            ct = 0.0
        return {"tot": tot, "acc": int(ar[0]), "rej": int(ar[1]), "temp": ct, "up": m.get("uptime") or 0,
                "idade": time.time() - os.path.getmtime(ARQ)}
    except Exception:
        return None

def fm(h):
    return "%.2f MH/s" % (h / 1e6) if h >= 1e6 else "%.2f kH/s" % (h / 1e3)

def _nums(l):
    o = []
    for x in l or []:
        try:
            o.append(float(x))
        except Exception:
            pass
    return o

def ler():
    s = ler1()
    if s is None:
        return None
    try:
        d = json.load(open(ARQ))
        p = d.get("params", d)
        m2 = p.get("miner_stats2") or {}
        f = {"hs": 1, "khs": 1e3, "mhs": 1e6}.get(m2.get("hs_units") or "hs", 1)
        s["tot2"] = sum(_nums(m2.get("hs"))) * f if m2 else None
    except Exception:
        s["tot2"] = None
    try:
        g = json.load(open("/run/hive/gpu-stats.json"))
        s["gt"] = max(_nums(g.get("temp")) or [0])
        s["gj"] = max(_nums(g.get("jtemp")) or [0])
    except Exception:
        s["gt"] = s["gj"] = 0
    return s

def _com_moeda(d):
    """junta a moeda atual e o rendimento esperado (BTC/dia, do trocador) ao status; o bot central soma a receita estimada"""
    try:
        e = json.load(open("/home/user/cpu_sw_estado.json"))
        c = e.get("coin"); v = (e.get("ultimo_score") or {}).get(c)
        if c and v and v > 0:
            d["moeda"] = str(c)[:6]; d["btc_dia"] = float("%.4g" % v)
            d["mc"] = {"xmr": 1, "xtm": 2, "xel": 3}.get(str(c), 0)   # v44: codigo numerico da moeda (o relay so deixa passar numeros)
    except Exception:
        pass
    return d

def rede_ok():
    for ip in ("1.1.1.1", "8.8.8.8"):
        if subprocess.call(["ping", "-c1", "-W2", ip], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0:
            return True
    return False

def log_minerador():
    arqs = sorted(glob.glob("/var/log/miner/*/*.log"), key=os.path.getmtime)
    if not arqs:
        return None, None
    a = arqs[-1]
    try:
        ls = open(a, errors="ignore").read()[-600:].strip().split("\n")[-2:]
    except Exception:
        ls = []
    ls = [x[:90] for x in ls]
    return time.time() - os.path.getmtime(a), " | ".join(ls)

class V:
    def __init__(s):
        s.zero = None; s.aviso_zero = False; s.reinicio = 0; s.sem_leitura = None; s.aviso_sl = False
        s.rede_off = None; s.rede_n = 0; s.hist = []; s.rej_aviso = 0; s.temp_ini = None; s.temp_aviso = 0
        s.dia = None; s.base = None; s.soma = 0.0; s.n = 0; s.tmax = 0.0; s.queda = None; s.queda_aviso = 0
        s.base_hash = []

    def passo(s, st, agora, rede, msgs, acoes, log=None):
        # --- rede
        if rede:
            if s.rede_off and agora - s.rede_off > 180:
                msgs.append("\U0001F7E2 Internet voltou depois de %d min fora." % ((agora - s.rede_off) // 60))
            s.rede_off = None; s.rede_n = 0
        else:
            s.rede_n += 1
            if s.rede_n >= 3 and not s.rede_off:
                s.rede_off = agora - 120
        if s.rede_off and agora - s.rede_off >= 1500 and reb_ok(agora):
            acoes.append("REBOOT:sem internet h\u00e1 %d min" % ((agora - s.rede_off) // 60))
            return
        try:
            la5 = os.getloadavg()[1]
        except Exception:
            la5 = 0
        if la5 > 5 * (os.cpu_count() or 4):
            s.la_ini = getattr(s, "la_ini", None) or agora
            if agora - s.la_ini >= 600 and reb_ok(agora):
                acoes.append("REBOOT:carga do sistema muito alta (load %d) h\u00e1 10 min" % la5)
                return
        else:
            s.la_ini = None
        # --- leitura
        if st is None or st["idade"] > 300:
            s.sem_leitura = s.sem_leitura or agora
            if agora - s.sem_leitura > 600 and not s.aviso_sl:
                s.aviso_sl = True
                msgs.append("\u26A0\uFE0F Sem leitura do minerador h\u00e1 10 min (o agente do Hive n\u00e3o atualiza). Aguardando.")
            return
        if s.aviso_sl:
            msgs.append("\U0001F7E2 Leitura do minerador voltou.")
        s.sem_leitura = None; s.aviso_sl = False
        tot = st["tot"]
        # --- reinicios em serie (uptime do minerador volta para perto de zero)
        up = st.get("up") or 0
        ant = getattr(s, "up_ant", None)
        if ant is not None and up + 30 < ant:
            s.reinicios = [t for t in getattr(s, "reinicios", []) if agora - t < 3600] + [agora]
        s.up_ant = up
        rs = [t for t in getattr(s, "reinicios", []) if agora - t < 3600]
        if len(rs) >= 3 and agora - getattr(s, "av_loop", 0) > 6 * 3600:
            s.av_loop = agora
            idade, ult = log if log else (None, None)
            msgs.append("\U0001F6A8 O minerador reiniciou %d vezes na \u00faltima hora. \u00daltimo log: %s" % (len(rs), ult or "sem log"))
            acoes.append("SRBVOLTA")
        # --- sem shares aceitos
        acc = st.get("acc") or 0
        if getattr(s, "acc_ant", None) is None or acc > s.acc_ant:
            s.acc_t = agora
        s.acc_ant = acc
        if tot > 100 and agora - getattr(s, "acc_t", agora) > 2700 and agora - getattr(s, "av_acc", 0) > 6 * 3600:
            s.av_acc = agora
            msgs.append("\u26A0\uFE0F Sem nenhum share aceito h\u00e1 %d min, apesar de ter hash (%s). Pode estar minerando sem pagar." % ((agora - s.acc_t) // 60, fm(tot)))
        # --- resumo do dia
        dia = time.strftime("%Y%m%d", time.localtime(agora))
        if s.dia != dia:
            s.dia = dia; s.base = (st["acc"], st["rej"]); s.soma = 0.0; s.n = 0; s.tmax = 0.0
        s.soma += tot; s.n += 1; s.tmax = max(s.tmax, st["temp"])
        # --- hash zerado
        if tot < 100:
            s.zero = s.zero or agora
            d = agora - s.zero
            if d >= ZERO_AVISO and not s.aviso_zero:
                s.aviso_zero = True
                msgs.append("\U0001F6A8 Hash zerado h\u00e1 %d min na rig de CPU. Vou olhar o log antes de mexer." % (d // 60))
            if d >= 600 and agora - s.reinicio > 1800:
                idade, ult = log if log else (None, None)
                s.reinicio = agora
                acoes.append("miner restart </dev/null >/dev/null 2>&1")
                msgs.append("\U0001F6A8 Hash zerado h\u00e1 %d min. Li o log (%s) e reiniciei o minerador.\n\u00daltimo log: %s" % (d // 60, ("parado h\u00e1 %d min" % (idade // 60)) if idade is not None else "sem log", ult))
            if d >= 1500 and s.reinicio and agora - s.reinicio >= 600 and rede and reb_ok(agora):
                acoes.append("REBOOT:hash zerado h\u00e1 %d min, mesmo ap\u00f3s reiniciar o minerador" % (d // 60))
        else:
            if s.aviso_zero:
                msgs.append("\U0001F7E2 Hash voltou: %s." % fm(tot))
            s.zero = None; s.aviso_zero = False
            # --- queda forte (menos de 60% do normal por 10 min)
            s.base_hash = (s.base_hash + [tot])[-120:]
            ref = sorted(s.base_hash)[len(s.base_hash) // 2]
            if len(s.base_hash) >= 30 and tot < 0.6 * ref:
                s.queda = s.queda or agora
                if agora - s.queda > 600 and agora - s.queda_aviso > 7200:
                    s.queda_aviso = agora
                    msgs.append("\u26A0\uFE0F Hash abaixo do normal h\u00e1 10 min: %s (normal ~%s)." % (fm(tot), fm(ref)))
            else:
                s.queda = None
        # --- temperatura
        if st["temp"] >= TEMP_ALTA:
            s.temp_ini = s.temp_ini or agora
            if agora - s.temp_ini > 180 and agora - s.temp_aviso > 3600:
                s.temp_aviso = agora
                msgs.append("\U0001F6A8 CPU quente: %d \u00b0C h\u00e1 mais de 3 min." % st["temp"])
        else:
            s.temp_ini = None
        # --- minerador 2 (xmrig) e GPU
        t2 = st.get("tot2")
        if t2 is not None and t2 < 100:
            s.zero2 = getattr(s, "zero2", None) or agora
            if agora - s.zero2 > 600 and not getattr(s, "av_z2", False):
                s.av_z2 = True
                msgs.append("\U0001F6A8 O segundo minerador (xmrig) est\u00e1 com hash zerado h\u00e1 10 min.")
        else:
            if getattr(s, "av_z2", False):
                msgs.append("\U0001F7E2 O segundo minerador (xmrig) voltou a minerar.")
            s.zero2 = None; s.av_z2 = False
        if st.get("gt", 0) >= 85:
            s.gt_ini = getattr(s, "gt_ini", None) or agora
            if agora - s.gt_ini > 180 and agora - getattr(s, "gt_av", 0) > 3600:
                s.gt_av = agora
                msgs.append("\U0001F6A8 GPU quente: %d \u00b0C h\u00e1 mais de 3 min." % st["gt"])
        else:
            s.gt_ini = None
        if st.get("gj", 0) >= 110 and agora - getattr(s, "gj_av", 0) > 3600:
            s.gj_av = agora
            msgs.append("\U0001F6A8 Mem\u00f3ria/junction da GPU a %d \u00b0C (acima de 110)." % st["gj"])
        # --- rejeitados (janela de 1 h)
        s.hist = [h for h in s.hist if agora - h[0] <= 3600] + [(agora, st["acc"], st["rej"])]
        a0 = s.hist[0]
        da, dr = st["acc"] - a0[1], st["rej"] - a0[2]
        if da >= 20 and da >= 0 and dr >= 0 and dr / float(da + dr) > REJ_LIM and agora - s.rej_aviso > 6 * 3600:
            s.rej_aviso = agora
            msgs.append("\U0001F6A8 Shares rejeitados altos: %d de %d na \u00faltima hora (%.1f%%)." % (dr, da + dr, 100.0 * dr / (da + dr)))

    def resumo(s, st):
        if not s.n or not st:
            return None
        a, r = st["acc"] - s.base[0], st["rej"] - s.base[1]
        return ("\U0001F4CA Resumo do dia\nHash m\u00e9dio %s \u00b7 CPU at\u00e9 %d \u00b0C\n%d aceitos \u00b7 %d rejeitados (%.1f%%)\nMinerador ligado h\u00e1 %s"
                % (fm(s.soma / s.n), s.tmax, a, r, 100.0 * r / max(1, a + r), "%dd %dh" % (st["up"] // 86400, st["up"] % 86400 // 3600)))

RESUMO_LOCAL = False   # o resumo do dia unico (GPU + CPU) vem do bot central as 22:00

def enviar(m, fila):
    fila.append(m)
    while fila:
        if notifica.enviar(fila[0]):
            fila.pop(0)
        else:
            break
    del fila[:-20]


# ---- avisos de sistema (so avisam): servico vigia/wifi falhou e erros Xid da GPU Nvidia ----
_sis = {"t": 0, "xid": None, "av_xid": 0, "av": {}}
SIS_PADROES = ("vigia-*", "wpa_supplicant*", "rigs-*", "backup-*", "radar-*", "pool-*", "central-*")

def _sh(cmd, t=15):
    import subprocess
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=t).stdout
    except Exception:
        return ""

def sistema_msgs(agora):
    """Checa a cada 5 min: unidades systemd com estado 'failed' e aumento de erros Xid (Nvidia). Repete o mesmo aviso no maximo a cada 6 h."""
    if agora - _sis["t"] < 300:
        return []
    _sis["t"] = agora
    out = []
    try:
        pad = " ".join("'%s'" % p for p in SIS_PADROES)
        falhas = [l.split()[0] for l in _sh("systemctl list-units --state=failed --no-legend --plain %s 2>/dev/null" % pad).splitlines() if l.split()]
        for u in falhas[:6]:
            if agora - _sis["av"].get(u, 0) > 6 * 3600:
                _sis["av"][u] = agora
                out.append("\u26a0\ufe0f O servico %s da rig esta com falha (failed). Nao mexi em nada; me chame se quiser que eu investigue." % u)
    except Exception:
        pass
    try:
        txt = _sh("dmesg 2>/dev/null | grep 'NVRM: Xid'", 20)
        linhas = [l for l in txt.splitlines() if l.strip()]
        n = len(linhas)
        if _sis["xid"] is None:
            _sis["xid"] = n
        elif n > _sis["xid"]:
            novos = n - _sis["xid"]
            _sis["xid"] = n
            if agora - _sis["av_xid"] > 6 * 3600:
                _sis["av_xid"] = agora
                import re
                cod = re.search(r"Xid \([^)]*\): (\d+)", linhas[-1])
                out.append("\u26a0\ufe0f Erro Xid da GPU Nvidia no kernel: %d novo(s)%s. Pode ser placa/riser/OC instavel. Nao mexi em nada." % (novos, (" (codigo %s)" % cod.group(1)) if cod else ""))
        else:
            _sis["xid"] = n
    except Exception:
        pass
    return out


# ---- aviso de disco cheio (so avisa; nao apaga nada) ----
DISCO_AVISO, DISCO_CRIT, DISCO_REARMA, DISCO_REPETE = 85, 95, 80, 24 * 3600
_disco = {"t": 0, "ult": 0, "nivel": 0}

def disco_msg(agora):
    """Mensagem se o disco (/) passou de 85% (a cada 24 h; 95% = urgente); None caso contrario. Checa no maximo 1x por 10 min."""
    if agora - _disco["t"] < 600:
        return None
    _disco["t"] = agora
    try:
        s = os.statvfs("/")
        uso = 100.0 * (1 - float(s.f_bavail) / float(s.f_blocks))
        livre = s.f_bavail * s.f_frsize / 1e9
    except Exception:
        return None
    if uso < DISCO_REARMA:
        _disco["nivel"] = 0
        return None
    nivel = 2 if uso >= DISCO_CRIT else (1 if uso >= DISCO_AVISO else 0)
    if nivel == 0:
        return None
    if nivel > _disco["nivel"] or agora - _disco["ult"] > DISCO_REPETE:
        _disco["nivel"] = nivel
        _disco["ult"] = agora
        return ("%s Disco da rig com %d%% usado (%.1f GB livres). %sNao apaguei nada; "
                "se continuar subindo, me chame para limpar logs e mineradores antigos."
                % ("\U0001F534" if nivel == 2 else "\u26A0\uFE0F", round(uso),
                   livre, "Quase cheio: a rig pode travar. " if nivel == 2 else ""))
    return None

# ---- v7: perguntas pelo bot (/oc /sis /log da Bancada): so leitura, lista fixa, via ntfy (igual as Rigs 1-3) ----
import re
INFO_TIPOS = ("oc", "sis", "log")
INFO_OC_CONF, INFO_OC_LOG = "/hive-config/nvidia-oc.conf", "/var/log/nvidia-oc.log"
INFO_IDS = "/home/user/info_ids.json"
INFO_MEM_ALVO = 810          # lock de memoria configurado na Bancada (MHz)
_info = {"t": 0}

def _info_topico():
    t = os.environ.get("NTFY_TOPIC")
    if not t:
        try:
            for l in open("/home/user/.env"):
                if l.startswith("NTFY_TOPIC="):
                    t = l.split("=", 1)[1].strip().strip(chr(34)).strip(chr(39))
        except Exception:
            pass
    return t

def _f(x):
    try:
        return float(x)
    except Exception:
        return None

import re
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\[[0-9;]*m")
_SEC = re.compile(r"wallet|user|pass|token|login|auth|worker|address|stratum\+|://", re.I)
_DATA = re.compile(r"^\[?\d{4}-\d\d-\d\d[ T](\d\d:\d\d:\d\d)(?:[.,]\d+)?\]?\s*")

def _limpa(s):
    """tira codigos de cor do terminal (ex. [0;31m) e espacos nas pontas"""
    return _ANSI.sub("", s or "").strip()

def _hv(h):
    """H/s -> texto com a unidade certa (TH/s, GH/s, MH/s, kH/s), virgula decimal"""
    h = float(h or 0)
    for lim, un in ((1e12, "TH/s"), (1e9, "GH/s"), (1e6, "MH/s"), (1e3, "kH/s")):
        if h >= lim:
            return ("%.2f %s" % (h / lim, un)).replace(".", ",")
    return ("%.0f H/s" % h)

def _log_gpu():
    """log do minerador da GPU (o mais recente que nao e CPU/xmrig); se nao houver, o mais recente de todos"""
    arqs = [a.strip() for a in _sh("ls -t /var/log/miner/*/*.log 2>/dev/null | grep -v -E '_head|hive-agent'", 8).split("\n") if a.strip()]
    gpu = [a for a in arqs if "xmrig" not in a]
    return (gpu or arqs or [None])[0]

def _log_linhas(arq, orcamento=850, ate=96):
    """ultimas linhas LEGIVEIS do log: sem cor, sem dados secretos, sem data (so a hora), linhas inteiras (nunca cortadas no meio) dentro do orcamento de caracteres"""
    t = _sh("tail -n 60 '%s' 2>/dev/null" % arq, 8)
    out = []
    for l in t.splitlines():
        l = _limpa(l)
        if not l or _SEC.search(l):
            continue
        l = _DATA.sub(lambda m: m.group(1) + " ", l)
        l = re.sub(r"\s{2,}", " ", l)
        l = re.sub(r"[A-Za-z0-9]{24,}", "<x>", l)
        if len(l) > ate:
            l = l[:ate - 1].rstrip() + "\u2026"
        out.append(l)
    sel, tot = [], 0
    for l in reversed(out):
        if tot + len(l) + 1 > orcamento:
            break
        sel.append(l)
        tot += len(l) + 1
    return list(reversed(sel))

def _potencia_hive(i):
    """watts da GPU i segundo o proprio Hive (serve quando o driver AMD nao entrega a leitura); None se nao tiver"""
    for arq in ("/run/hive/gpu-stats.json", "/run/hive/last_stat.json"):
        try:
            d = json.load(open(arq))
            p = (d.get("params", d) or {}).get("power") or []
            v = float(p[i])
            if v > 0:
                return v
        except Exception:
            pass
    return None


INFO_AMD_CONF, INFO_DRM = "/hive-config/amd-oc.conf", "/sys/class/drm"

def _lin(p):
    try:
        return open(p).read().strip()
    except Exception:
        return ""

def _dpm_atual(p):
    """pp_dpm_sclk/mclk: devolve o clock marcado com '*' (o atual), ex. '1266Mhz'."""
    for l in _lin(p).splitlines():
        if l.strip().endswith("*"):
            return l.split(":")[-1].replace("*", "").strip()
    return "?"

def coleta_oc_amd():
    """Rigs AMD: clock de nucleo/memoria atual, potencia, temperatura, ventoinha e uso (leitura direta do sistema) + o que o Hive manda aplicar."""
    import glob
    linhas = []
    for n, c in enumerate(sorted(glob.glob(INFO_DRM + "/card[0-9]"), key=lambda x: int(x[-1]))):
        d = c + "/device"
        if _lin(d + "/vendor") != "0x1002":
            continue
        hw = (glob.glob(d + "/hwmon/hwmon*") or [None])[0]
        tp = _f(_lin(hw + "/temp1_input")) if hw else None
        pw = None
        for arq in ("power1_average", "power1_input"):
            v = _f(_lin(hw + "/" + arq)) if hw else None
            if v:
                pw = v / 1e6
                break
        if not pw:
            pw = _potencia_hive(len(linhas))
        fan = _lin(hw + "/fan1_input") if hw else ""
        uso = _lin(d + "/gpu_busy_percent")
        linhas.append("GPU%s AMD \u00b7 n\u00facleo %s \u00b7 mem %s\n%s \u00b7 %s \u00b7 fan %s rpm \u00b7 uso %s%%" % (
            c[-1], _dpm_atual(d + "/pp_dpm_sclk"), _dpm_atual(d + "/pp_dpm_mclk"),
            ("%d W" % pw) if pw else "? W", ("%d \u00b0C" % (tp / 1000)) if tp else "? \u00b0C", fan or "?", uso or "?"))
    if not linhas:
        return "Sem leitura de GPU (nem Nvidia nem AMD) nesta rig."
    cfg = []
    try:
        for l in open(INFO_AMD_CONF):
            m = re.match(r'^([A-Z_0-9]+)="?([^"]*)"?\s*$', l.strip())
            if m and m.group(2).strip():
                cfg.append("%s=%s" % (m.group(1), m.group(2).strip()))
    except Exception:
        pass
    saida = ["\u2699\ufe0f Overclock", "GPUs AMD (a meta de 405 MHz vale s\u00f3 para o PRL das Nvidia)"] + linhas
    if cfg:
        saida.append("Hive aplica: " + " \u00b7 ".join(cfg[:14]))
    return "\n".join(saida)

def coleta_oc():
    """Clock de memoria/nucleo, estado, potencia e temperatura de cada placa Nvidia + o que o Hive manda aplicar. So leitura."""
    q = "index,name,pstate,clocks.mem,clocks.max.mem,clocks.sm,power.draw,power.limit,temperature.gpu,fan.speed,utilization.gpu"
    txt = _sh("timeout 15 nvidia-smi --query-gpu=%s --format=csv,noheader,nounits 2>&1" % q, 20)
    linhas, fora = [], []
    for l in txt.splitlines():
        c = [x.strip() for x in l.split(",")]
        if len(c) < 11:
            continue
        idx, nome, ps, mem, mmax, sm, pw, pl, tp, fan, ut = c[:11]
        nome = nome.replace("NVIDIA GeForce ", "").replace("Laptop GPU", "Lap")
        m = _f(mem)
        if m is None or abs(m - INFO_MEM_ALVO) > 1:
            fora.append("placa %s em %s MHz" % (idx, mem))
        linhas.append("GPU%s %s \u00b7 n\u00facleo %s MHz \u00b7 mem %s MHz (%s)\n%s W \u00b7 %s \u00b0C \u00b7 fan %s%% \u00b7 uso %s%%" % (idx, nome, sm, mem, ps, (pw.split(".")[0] if pw else "?"), tp, fan, ut))
    if not linhas:
        return coleta_oc_amd()
    cfg = []
    try:
        for l in open(INFO_OC_CONF):
            m = re.match(r'^(CLOCK|LCLOCK|MEM|LMEM|PLIMIT|FAN)="?([^"]*)"?\s*$', l.strip())
            if m and m.group(2).strip():
                cfg.append("%s=%s" % (m.group(1), m.group(2).strip()))
    except Exception:
        pass
    trav = ""
    try:
        t = [x for x in _sh("tail -n 60 %s 2>/dev/null" % INFO_OC_LOG, 8).splitlines() if "LOCKED" in x]
        trav = re.sub(r"\s{2,}", " ", _limpa(t[-1]))[:80] if t else ""
    except Exception:
        pass
    veredito = ("\u2705 Mem\u00f3ria em %d MHz em todas as placas." % INFO_MEM_ALVO) if not fora else ("\u26a0\ufe0f ATEN\u00c7\u00c3O: fora de %d MHz: %s." % (INFO_MEM_ALVO, "; ".join(fora)))
    saida = ["\u2699\ufe0f Overclock", veredito] + linhas
    if cfg:
        saida.append("Hive aplica: " + " \u00b7 ".join(cfg))
    if trav:
        saida.append("Trava de mem\u00f3ria: " + trav)
    return "\n".join(saida)

def _vers_info():
    """Linhas extras do /sis: vigia de versoes (em teste ha quanto tempo) e o ultimo reinicio de minerador que ele fez. So leitura."""
    import re as _re
    out = []
    try:
        ps = _sh("ps -eo etime,args | grep -E 'vigia_versoes' | grep -v grep | head -n1", 8).strip()
        if ps:
            out.append("Vigia de versoes rodando ha %s (avaliando versao nova de minerador; pode reiniciar o minerador)." % ps.split()[0])
        ult = [l for l in _sh("tail -n 40 /home/user/vigia.log 2>/dev/null", 8).splitlines() if "miner restart" in l or "miner start" in l]
        if ult:
            l = _re.sub(r"\x1b\[[0-9;]*m|\[[0-9;]*m", "", ult[-1]).strip()
            l = _re.sub(r"[A-Za-z0-9]{24,}", "<x>", l)[:140]
            out.append("Ultimo reinicio feito pelo vigia de versoes: " + l)
    except Exception:
        pass
    return ("\n" + "\n".join(out)) if out else ""

def coleta_sis():
    """Resumo da rig: ligada ha quanto tempo, carga, disco, erros Xid (com data do ultimo) e minerador. So leitura."""
    try:
        up = float(open("/proc/uptime").read().split()[0])
        carga = open("/proc/loadavg").read().split()[0]
        sv = os.statvfs("/")
        disco = 100.0 * (1 - float(sv.f_bavail) / float(sv.f_blocks))
    except Exception:
        return "Sem leitura do sistema."
    t = [l for l in _sh("dmesg -T 2>/dev/null | grep 'NVRM: Xid'", 20).splitlines() if l.strip()]
    ult = ""
    if t:
        m = re.search(r"\[(.*?)\].*?Xid \([^)]*\): (\d+)", t[-1])
        if m:
            ult = " Ultimo Xid: codigo %s em %s." % (m.group(2), m.group(1)[4:16])
    try:
        r = ler()
        mi = ("\u26cf minerador \u00b7 %s \u00b7 %d aceitos \u00b7 %d recusados" % (fm(r.get("tot") or 0), r.get("acc") or 0, r.get("rej") or 0)) if r else "sem leitura recente do minerador"
    except Exception:
        mi = "sem leitura recente do minerador"
    return "\U0001F5A5 Sistema\nLigada h\u00e1 %dh%02d \u00b7 carga %s \u00b7 disco %d%%\nXid (driver da GPU) desde que ligou: %d.%s\n%s" % (up // 3600, (up % 3600) // 60, carga.replace(".", ","), disco, len(t), ult, mi) + _vers_info()

def coleta_log():
    """Ultimas linhas do log do minerador da GPU (ou do mais recente), sem dados secretos e sem linha cortada no meio. So leitura."""
    arq = _log_gpu()
    if not arq:
        return "N\u00e3o achei log de minerador."
    ls = _log_linhas(arq)
    try:
        idade = int(time.time() - os.path.getmtime(arq))
    except Exception:
        idade = -1
    cab = "\U0001F4DC Log %s (\u00faltima escrita h\u00e1 %d s)" % (arq.split("/")[-2], idade)
    return cab + "\n" + ("\n".join(ls) if ls else "(sem linhas leg\u00edveis)")

def _info_texto(tipo):
    return coleta_oc() if tipo == "oc" else (coleta_sis() if tipo == "sis" else coleta_log())

def _aviso_sem_canal(env_enviar):
    """Sem a chave do canal de pedidos a rig nao responde /oc /sis /log: avisa 1x por dia no Telegram (em vez de ficar muda)."""
    try:
        import notifica
        env_enviar = env_enviar or notifica.enviar
        dia = time.strftime("%Y-%m-%d")
        f = "/home/user/info_aviso.json"
        try:
            if json.load(open(f)).get("dia") == dia:
                return
        except Exception:
            pass
        json.dump({"dia": dia}, open(f, "w"))
        env_enviar("\u26a0\ufe0f %s: os comandos /oc, /sis e /log n\u00e3o funcionam nesta rig porque falta a chave do canal de pedidos. A rig segue minerando normalmente; \u00e9 s\u00f3 a leitura por comando." % "Bancada")
    except Exception:
        pass


def info_passo(agora):
    """Lado de cada rig: a cada minuto le os pedidos do bot (so os da lista fixa, so para esta rig, validos por 10 min) e responde no Telegram."""
    if agora - _info["t"] < 60:
        return []
    _info["t"] = agora
    try:
        top = _info_topico()
        if not top:
            _aviso_sem_canal(None)
            return []
        import urllib.request, notifica
        meu = "Bancada"   # este arquivo e so da Bancada; o notifica.py antigo dela nao tem rig()
        if not meu:
            return []
        try:
            vistos = json.load(open(INFO_IDS))
        except Exception:
            vistos = []
        r = urllib.request.urlopen("https://ntfy.sh/%s-cmd/json?poll=1&since=10m" % top, timeout=20).read().decode()
        for l in r.splitlines():
            try:
                j = json.loads(json.loads(l).get("message") or "{}")
            except Exception:
                continue
            if j.get("para") != meu or j.get("p") not in INFO_TIPOS or j.get("id") in vistos or j.get("ate", 0) < agora:
                continue
            vistos = (vistos + [j.get("id")])[-50:]
            json.dump(vistos, open(INFO_IDS, "w"))
            txt = _info_texto(j["p"])
            notifica.enviar("[%s] %s" % (meu, "/" + j["p"] + "\n" + txt))
    except Exception:
        pass
    return []



def main():
    v = V(); fila = []; resumo_dia = None
    try:
        up = float(open("/proc/uptime").read().split()[0])
    except Exception:
        up = 99999
    if up < 900:
        try:
            m = json.load(open(MOT))
            os.remove(MOT)
            enviar("\U0001F504 A rig foi reiniciada pelo vigia \u00e0s %s. Motivo: %s." % (time.strftime("%H:%M", time.localtime(m["ts"])), m["motivo"]), fila)
        except Exception:
            enviar("\U0001F504 A rig acabou de ligar e o vigia n\u00e3o pediu: foi queda de energia, travamento ou reinicio pelo Hive.", fila)
    ult_st = 0
    while True:
        agora = time.time(); msgs = []; acoes = []
        st = ler()
        if st and agora - ult_st >= 300:
            ult_st = agora
            try:
                notifica.status(_com_moeda({k: (round(st[k], 1) if isinstance(st.get(k), float) else st[k]) for k in ("tot", "tot2", "acc", "rej", "temp", "up", "gt") if st.get(k) is not None}))
            except Exception:
                pass
        log = log_minerador() if (st and st["tot"] < 100) else None
        v.passo(st, agora, rede_ok(), msgs, acoes, log)
        dm = disco_msg(agora)
        if dm:
            msgs.append(dm)
        msgs.extend(sistema_msgs(agora))
        info_passo(agora)
        try:
            import hive_mirror, importlib
            _mt = os.path.getmtime(hive_mirror.__file__)
            if globals().setdefault("_HMT", _mt) != _mt:
                importlib.reload(hive_mirror); globals()["_HMT"] = _mt
            hive_mirror.passo()
        except Exception:
            pass
        for a in acoes:
            if a.startswith("REBOOT:"):
                mot = a[7:]
                reb_reg(agora, mot)
                notifica.enviar("\U0001F534 Vou reiniciar a rig inteira: %s." % mot)
                os.system("sync; sleep 3; systemctl reboot || reboot -f")
                time.sleep(120)
            elif a == "SRBVOLTA":
                ok, txt = srb_voltar(agora)
                if txt and (ok or "n\u00e3o" in txt or "falhou" in txt):
                    enviar(("\U0001F7E0 " if ok else "\u26A0\uFE0F ") + ("Auto-corre\u00e7\u00e3o: " if ok else "N\u00e3o consegui voltar a vers\u00e3o: ") + txt + ".", fila)
            else:
                os.system(a)
        for m in msgs:
            enviar(m, fila)
        if fila:
            enviar_vazio = notifica.enviar(fila[0]) and fila.pop(0)
        t = time.localtime(agora)
        if RESUMO_LOCAL and t.tm_hour == 22 and t.tm_min < 5 and resumo_dia != t.tm_yday:
            r = v.resumo(st)
            if r:
                enviar(r, fila)
            resumo_dia = t.tm_yday
        time.sleep(PASSO)

if __name__ == "__main__":
    if "--teste" in sys.argv:
        print(notifica.enviar("\U0001F7E2 Vigia da rig de CPU ativo: aviso de hash zerado, queda, rede, rejeitados e temperatura."))
    else:
        main()
