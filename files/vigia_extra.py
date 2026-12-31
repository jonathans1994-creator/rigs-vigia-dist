#!/usr/bin/env python3
# Vigia extra (so avisa, nao mexe em nada): minerador reiniciando em loop
# (v6: /oc e /sis pelo bot) (v5: erro Xid -> reinicia minerador e, se nao voltar, a rig; Rig 2 resgata a Rig 1 pela tomada)
# e minerador sem nenhum share aceito por muito tempo.
import json, os, sys, time
sys.path.insert(0, "/home/user")
STAT = os.environ.get("VE_STAT", "/run/hive/last_stat.json")
LOOP_N, LOOP_JAN, LOOP_REAL = 4, 3600, 6 * 3600
SEM_SHARE, SEM_REAL = 2700, 6 * 3600

def enviar(msg):
    try:
        import notifica
        notifica.enviar(msg)
    except Exception as e:
        print("sem envio:", e, msg)

def ler():
    try:
        if time.time() - os.path.getmtime(STAT) > 300:
            return None
        d = json.load(open(STAT))
        m = (d.get("params", d) or {}).get("miner_stats") or {}
        ar = m.get("ar") or [0, 0]
        hs = m.get("hs") or []
        tot = sum(float(x) for x in hs if isinstance(x, (int, float))) if isinstance(hs, list) else float(hs or 0)
        return int(m.get("uptime") or 0), int(ar[0] or 0), tot, str(m.get("algo") or "?")
    except Exception:
        return None

class Vigia:
    def __init__(self):
        self.up = None; self.reinicios = []; self.av_loop = 0
        self.acc = None; self.acc_t = None; self.av_acc = 0

    def passo(self, st, agora):
        if st is None:
            return []
        up, acc, hs, algo = st
        out = []
        if self.up is not None and up + 30 < self.up:
            self.reinicios.append(agora)
        self.up = up
        self.reinicios = [t for t in self.reinicios if agora - t < LOOP_JAN]
        if len(self.reinicios) >= LOOP_N and agora - self.av_loop > LOOP_REAL:
            self.av_loop = agora
            out.append("🔁 O minerador (%s) reiniciou %d vezes na última hora. Algo está errado "
                       "(versão nova ruim, placa instável ou OC). Não mexi em nada." % (algo, len(self.reinicios)))
        if self.acc is None or self.acc_t is None or acc > self.acc or up < 60:
            self.acc_t = agora
        self.acc = acc
        if hs > 0 and up > SEM_SHARE and agora - self.acc_t > SEM_SHARE and agora - self.av_acc > SEM_REAL:
            self.av_acc = agora
            out.append("⚠️ Nenhum share aceito há %d min (%s), apesar de ter hash. Pode estar minerando sem pagar. "
                       "Não mexi em nada." % ((agora - self.acc_t) // 60, algo))
        return out


# ---- avisos de sistema (so avisam): servico vigia/wifi falhou e erros Xid da GPU Nvidia ----
_sis = {"t": 0, "xid": None, "av_xid": 0, "av": {}}
SIS_IGNORAR = ("wpa_supplicant@wlan0.service",)  # falha antiga conhecida (Rig 3, Wi-Fi); nao repetir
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
        for u in [f for f in falhas if f not in SIS_IGNORAR][:6]:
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
                out.append("\u26a0\ufe0f Erro Xid da GPU Nvidia no kernel: %d novo(s)%s. Pode ser placa/riser/OC instavel. %s" % (novos, (" (codigo %s)" % cod.group(1)) if cod else "", "Vou reiniciar o minerador e, se nao voltar, a rig." if (cod and int(cod.group(1)) in XID_FATAIS) else "Nao mexi em nada."))
            xid_evento(linhas[-novos:], agora)
        else:
            _sis["xid"] = n
    except Exception:
        pass
    return out


# ---- erro de driver Xid: reinicia o minerador e, se nao voltar, a rig inteira (limite de reinicios) ----
XID_FATAIS = (154, 79, 62, 119, 120, 140, 74)   # "GPU caiu / precisa reset": so reiniciar resolve
XID_EST, XID_LOG = "/home/user/xid_estado.json", "/home/user/xid_log.jsonl"
XID_ESPERA_MINER, XID_ESPERA_REBOOT = 60, 240   # s: apos o erro reinicia o minerador; 4 min depois confere
XID_MAX_REBOOTS, XID_JANELA, XID_UPTIME_MIN = 2, 3 * 3600, 600

def _xid_ler():
    try:
        return json.load(open(XID_EST))
    except Exception:
        return {"fase": 0, "t0": 0, "reboots": []}

def _xid_salvar(e):
    try:
        json.dump(e, open(XID_EST, "w"))
    except Exception:
        pass

def _xid_cod(l):
    import re
    m = re.search(r"Xid \(([^)]*)\): (\d+)", l)
    return (m.group(2), m.group(1)) if m else (None, None)

def xid_evento(novas, agora):
    """Anota o erro (codigo, placa, clocks/temp na hora) em xid_log.jsonl e arma a recuperacao se for do tipo fatal."""
    fatal = False
    for l in novas:
        cod, pci = _xid_cod(l)
        if cod and int(cod) in XID_FATAIS:
            fatal = True
        try:
            ins = _sh("timeout 10 nvidia-smi --query-gpu=index,pci.bus_id,clocks.sm,temperature.gpu --format=csv,noheader 2>&1 | head -n 8", 14).strip().replace("\n", " | ")
            with open(XID_LOG, "a") as f:
                f.write(json.dumps({"t": int(agora), "cod": cod, "pci": pci, "gpus": ins[:300]}) + "\n")
        except Exception:
            pass
    e = _xid_ler()
    if fatal and e.get("fase", 0) == 0:
        e.update({"fase": 1, "t0": int(agora), "xid0": _sis.get("xid")})
        _xid_salvar(e)

def xid_passo(agora):
    """Roda a cada minuto. Fase 1: reinicia o minerador. Fase 2: se nao voltou a minerar, reinicia a rig (max 2 por 3 h)."""
    out = []
    try:
        e = _xid_ler()
        fase = e.get("fase", 0)
        if fase == 0:
            return out
        up = float(open("/proc/uptime").read().split()[0])
        if fase == 1 and agora - e["t0"] >= XID_ESPERA_MINER:
            if up < XID_UPTIME_MIN:
                e["fase"] = 0
                _xid_salvar(e)
                out.append("\U0001F534 Erro Xid logo depois de ligar a rig (ligada ha %d min). Nao reiniciei de novo para nao entrar em loop; isso indica overclock/placa instavel: preciso baixar o clock." % (up // 60))
                return out
            try:
                _a = _log_gpu()
                ult = " | ".join(_log_linhas(_a, 300, 100)[-3:]) if _a else ""
            except Exception:
                ult = ""
            _sh("systemd-run --scope --quiet miner restart </dev/null >/tmp/xid_restart.out 2>&1", 90)
            e.update({"fase": 2, "t1": int(agora)})
            _xid_salvar(e)
            out.append("\U0001F7E0 Erro Xid da GPU: li o log do minerador (%s) e reiniciei o minerador. Em 4 min confiro se voltou." % (ult or "sem log"))
        elif fase == 2 and agora - e.get("t1", agora) >= XID_ESPERA_REBOOT:
            r = ler()
            novos = (_sis.get("xid") or 0) > (e.get("xid0") or 0)
            if r and r[2] > 0 and r[0] >= 120 and not novos:
                e["fase"] = 0
                _xid_salvar(e)
                out.append("\u2705 Depois do erro Xid o minerador voltou a minerar (sem reiniciar a rig). Vale ajustar o overclock mesmo assim.")
                return out
            rb = [t for t in e.get("reboots", []) if agora - t < XID_JANELA]
            e["reboots"] = rb
            if len(rb) >= XID_MAX_REBOOTS or up < XID_UPTIME_MIN:
                e["fase"] = 0
                _xid_salvar(e)
                out.append("\U0001F534 Erro Xid e o minerador nao voltou, mas NAO reiniciei a rig (limite de %d reinicios em 3 h atingido ou rig ligada ha pouco). Preciso de ajuda." % XID_MAX_REBOOTS)
                return out
            rb.append(int(agora))
            e.update({"fase": 0, "reboots": rb})
            _xid_salvar(e)
            enviar("\U0001F534 Erro Xid da GPU e o minerador nao voltou: reiniciando a rig inteira agora (reinicio %d de %d em 3 h). Depois te aviso; o overclock precisa de ajuste." % (len(rb), XID_MAX_REBOOTS))
            import subprocess
            subprocess.Popen(["bash", "-c", "sync; sleep 5; reboot"])
    except Exception:
        pass
    return out


# ---- resgate da Rig 1 (roda so na Rig 2, a que tem energia_r2.py): se a tomada da Rig 1 fica ligada mas com consumo baixo por 30 min, corta e religa ----
RES_EST, RES_OFF = "/home/user/resgate_r1.json", "/home/user/resgate_off"
RES_WATTS, RES_MIN, RES_MAX, RES_JANELA, RES_PAUSA = 300, 30 * 60, 2, 3 * 3600, 20 * 60
_res = {"t": 0}

def resgate_msgs(agora):
    """Rig 1 e a que o bot mora: se ela travar de vez, a Rig 2 (outro local) faz o 'desliga e liga' pela tomada Tuya. Max 2 por 3 h. Arquivo resgate_off desliga a regra."""
    out = []
    try:
        if not os.path.exists("/home/user/energia_r2.py") or os.path.exists(RES_OFF) or agora - _res["t"] < 60:
            return out
        _res["t"] = agora
        try:
            e = json.load(open(RES_EST))
        except Exception:
            e = {"baixo_desde": None, "ciclos": []}
        for l in open("/home/user/.env"):
            if "=" in l and not l.startswith("#"):
                k, v = l.strip().split("=", 1)
                os.environ.setdefault(k, v.strip().strip(chr(34)).strip(chr(39)))
        import tomada as tm
        est, w = tm.estado("rig1")
        if est != "ligada" or w is None or w >= RES_WATTS:
            e["baixo_desde"] = None
            json.dump(e, open(RES_EST, "w"))
            return out
        if not e.get("baixo_desde"):
            e["baixo_desde"] = int(agora)
            json.dump(e, open(RES_EST, "w"))
            return out
        if agora - e["baixo_desde"] < RES_MIN:
            json.dump(e, open(RES_EST, "w"))
            return out
        ciclos = [t for t in e.get("ciclos", []) if agora - t < RES_JANELA]
        if len(ciclos) >= RES_MAX or (ciclos and agora - ciclos[-1] < RES_PAUSA):
            e["ciclos"] = ciclos
            json.dump(e, open(RES_EST, "w"))
            if agora - e.get("av_lim", 0) > 6 * 3600:
                e["av_lim"] = int(agora); json.dump(e, open(RES_EST, "w"))
                out.append("\U0001F534 A Rig 1 continua parada (consumo %d W) mas ja fiz %d desliga/liga nas ultimas 3 h; nao vou insistir. Precisa de voce." % (w, len(ciclos)))
            return out
        ok1, m1 = tm.comando("rig1", False)
        time.sleep(15)
        ok2, m2 = tm.comando("rig1", True)
        ciclos.append(int(agora))
        e.update({"ciclos": ciclos, "baixo_desde": None})
        json.dump(e, open(RES_EST, "w"))
        out.append("\U0001F6A8 A Rig 1 ficou %d min ligada mas parada (%d W). Fiz o desliga e liga pela tomada a partir da Rig 2 (%s). Em alguns minutos confira se voltou a minerar." % (RES_MIN // 60, w, "ok" if (ok1 and ok2) else "a tomada recusou um dos comandos"))
    except Exception:
        pass
    return out


# ---- perguntas pelo bot (/oc, /sis): so leitura, lista fixa; o bot central pede por ntfy e a rig responde no Telegram ----
INFO_TIPOS = ("oc", "sis", "log", "auditoria", "chaves")
INFO_OC_CONF, INFO_OC_LOG = "/hive-config/nvidia-oc.conf", "/var/log/nvidia-oc.log"
INFO_IDS = "/home/user/info_ids.json"
INFO_MEM_ALVO = 405          # clock de memoria esperado no PRL (MHz)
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

def _minerador_txt():
    """Minerador(es) a partir do status do Hive, com a unidade certa (o Hive manda em kH/s ou H/s conforme hs_units)."""
    try:
        if time.time() - os.path.getmtime(STAT) > 300:
            return "\u26cf sem leitura recente do minerador"
        d = json.load(open(STAT))
        p = d.get("params", d) or {}
        un = {"hs": 1, "khs": 1e3, "mhs": 1e6, "ghs": 1e9, "ths": 1e12}
        linhas = []
        for chave, tit in (("miner_stats", "\u26cf"), ("miner_stats2", "\u26cf 2\u00ba")):
            m = p.get(chave) or {}
            hs = m.get("hs") or []
            tot = (sum(float(x) for x in hs if isinstance(x, (int, float))) if isinstance(hs, list) else float(hs or 0)) * un.get(m.get("hs_units") or "khs", 1e3)
            if tot <= 0:
                continue
            ar = m.get("ar") or [0, 0]
            up = int(m.get("uptime") or 0)
            _nm = {"rx/0": "XMR (CPU)", "xmrig": "XMR (CPU)"}.get(str(m.get("algo") or "?").lower(), str(m.get("algo") or "?"))
            linhas.append("%s %s \u00b7 %s \u00b7 %d share(s) aceito(s) \u00b7 h\u00e1 %d min" % (tit, _nm, _hv(tot), int(ar[0] or 0), up // 60))
        return "\n".join(linhas) if linhas else "\u26cf minerador sem hash agora"
    except Exception:
        return "\u26cf sem leitura recente do minerador"

def coleta_sis():
    """Resumo da rig: ligada ha quanto tempo, carga, disco, falhas de driver (Xid) e minerador. So leitura."""
    try:
        up = float(open("/proc/uptime").read().split()[0])
        carga = open("/proc/loadavg").read().split()[0]
        sv = os.statvfs("/")
        disco = 100.0 * (1 - float(sv.f_bavail) / float(sv.f_blocks))
    except Exception:
        return "Sem leitura do sistema."
    xid = len([l for l in _sh("dmesg 2>/dev/null | grep 'NVRM: Xid'", 20).splitlines() if l.strip()])
    ult = ""
    try:
        ls = open(XID_LOG).read().splitlines()
        if ls:
            j = json.loads(ls[-1])
            ult = " \u00b7 \u00faltima: c\u00f3digo %s em %s" % (j.get("cod"), time.strftime("%d/%m %H:%M", time.localtime(j.get("t", 0))))
    except Exception:
        pass
    return "\U0001F5A5 Sistema\nLigada h\u00e1 %dh%02d \u00b7 carga %s \u00b7 disco %d%%\nXid (driver da GPU) desde que ligou: %d%s\n%s" % (up // 3600, (up % 3600) // 60, carga.replace(".", ","), disco, xid, ult, _minerador_txt()) + _vers_info()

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

import ast
AUD_ARQS = ("central_bot", "pool_krx", "switcher_krx_prl", "saude_rigs", "tempo_moedas", "radar_moedas", "exaustor", "energia", "notifica")
_AUD_FMT = re.compile(r"%\.\d[fe]|:\.\d[fe]\}")
_AUD_OK = ("virg(", 'replace(".", ",")', "replace('.', ',')", "fh(", "_hv(", "fm(", "cpu_fm(", "_vc(", "fmt")
_AUD_SEG = re.compile(r"token|wallet|passw|secret|api\.telegram|://|bot[0-9]{6,}|[0-9]{8,}:[A-Za-z0-9_-]{30,}", re.I)

def _aud_pai(t):
    par = {}
    for n in ast.walk(t):
        for c in ast.iter_child_nodes(n):
            par[c] = n
    return par

def coleta_aud(modo=""):
    """Auditoria SOMENTE LEITURA dos textos das mensagens nos arquivos da propria rig (lista fixa): '%%' que sairia literal e numero decimal com ponto.
    Com 'cpu' mostra o codigo do calculo da receita das CPUs. Nao executa nem altera nada, nao mostra linhas com segredos."""
    achou1, achou2, ausentes, src = [], [], [], {}
    for nome in AUD_ARQS:
        arq = "/home/user/%s.py" % nome
        try:
            fonte = open(arq, encoding="utf-8").read()
            t = ast.parse(fonte)
        except FileNotFoundError:
            continue
        except Exception:
            ausentes.append(nome); continue
        src[nome] = (fonte, t)
        par = _aud_pai(t)
        for n in ast.walk(t):
            if not (isinstance(n, ast.Constant) and isinstance(n.value, str)):
                continue
            v = n.value
            if "%%" in v:
                cur, ok = n, False
                while True:
                    p = par.get(cur)
                    if isinstance(p, ast.BinOp) and isinstance(p.op, ast.Mod) and p.left is cur:
                        ok = True; break
                    if isinstance(p, ast.BinOp) and isinstance(p.op, ast.Add) and p.left is cur:
                        cur = p; continue
                    break
                if not ok:
                    achou1.append("%s:%d" % (nome, n.lineno))
            if _AUD_FMT.search(v):
                cur = n
                while par.get(cur) is not None and not isinstance(cur, ast.stmt):
                    cur = par[cur]
                seg = ast.get_source_segment(fonte, cur) or ""
                if not any(k in seg for k in _AUD_OK) and "print(" not in seg and "log(" not in seg:
                    achou2.append("%s:%d" % (nome, n.lineno))
    L = ["\U0001F50E Auditoria dos textos (s\u00f3 leitura) \u00b7 %d arquivos lidos" % len(src)]
    L.append("\u2022 '%%' que sairia literal: " + (", ".join(achou1[:12]) if achou1 else "nenhum"))
    L.append("\u2022 n\u00famero decimal com ponto (talvez): %d%s" % (len(achou2), (" \u00b7 " + ", ".join(achou2[:14])) if achou2 else ""))
    if ausentes:
        L.append("\u2022 n\u00e3o consegui ler: " + ", ".join(ausentes))
    if modo == "cpu" and "central_bot" in src:
        fonte, t = src["central_bot"]
        for n in ast.walk(t):
            if isinstance(n, ast.FunctionDef) and n.name in ("cpu_rec_periodo", "bloco_cpu_rec"):
                seg = (ast.get_source_segment(fonte, n) or "").splitlines()
                seg = [l for l in seg if not _AUD_SEG.search(l)]
                L.append("\n\u2699 %s (%d linhas)\n%s" % (n.name, len(seg), "\n".join(x[:110] for x in seg[:34])))
    return "\n".join(L)[:3600]

def coleta_ver(nome, ini, fim):
    """Mostra linhas de um arquivo da lista fixa (so leitura, ate 45 linhas, sem linhas com segredos)."""
    if nome not in AUD_ARQS:
        return "Arquivo fora da lista: " + ", ".join(AUD_ARQS)
    try:
        ls = open("/home/user/%s.py" % nome, encoding="utf-8").read().splitlines()
    except Exception:
        return "Nao consegui ler %s." % nome
    ini = max(1, ini); fim = min(len(ls), max(ini, fim), ini + 44)
    out = ["%s linhas %d-%d de %d" % (nome, ini, fim, len(ls))]
    for i in range(ini, fim + 1):
        l = ls[i - 1]
        out.append("%d %s" % (i, "(linha omitida)" if _AUD_SEG.search(l) else l[:120]))
    return "\n".join(out)[:3800]

def coleta_chaves():
    """Formato da configuracao do Hive (SO leitura): nomes das variaveis de rig.conf e wallet.conf e so valores nao secretos
    (MINER, MINER2, moeda e pool kryptex). Nunca mostra usuario, carteira, senha nem tokens."""
    import glob
    out = ["\U0001F511 Config do Hive (s\u00f3 nomes)"]
    for arq, so_miner in (("/hive-config/rig.conf", True), ("/hive-config/wallet.conf", False)):
        try:
            t = open(arq, encoding="utf-8", errors="replace").read()
        except Exception:
            out.append("%s: sem leitura" % arq.split("/")[-1]); continue
        chaves = re.findall(r"^([A-Z][A-Z0-9_]*)=", t, re.M)
        if so_miner:
            for k in ("MINER", "MINER2"):
                m = re.search(r"^%s=(.*)$" % k, t, re.M)
                out.append("%s=%s" % (k, re.sub(r"[^A-Za-z0-9_.-]", "", m.group(1)) if m else "(nao existe)"))
            out.append("rig.conf: %d variaveis" % len(chaves))
        else:
            ver = [k for k in chaves if k.startswith(("XMRIG", "SRBMINER", "CUSTOM", "MINER"))]
            out.append("wallet.conf: %d variaveis; do CPU/minerador: %s" % (len(chaves), ", ".join(ver) or "nenhuma"))
            m = re.search(r'^XMRIG_NEW_URL="([^"]*)"', t, re.M)
            if m:
                u = [x.strip() for x in m.group(1).splitlines() if re.fullmatch(r"[a-z0-9.-]+\.kryptex\.network:\d+", x.strip())]
                out.append("XMRIG_NEW_URL: %s" % (", ".join(u) if u else "(fora do padrao kryptex; oculto)"))
            m = re.search(r'"xmrig-new":\{"coin":"([A-Z]+)"', t)
            out.append("moeda marcada (xmrig-new): %s" % (m.group(1) if m else "(nao achei)"))
    try:   # hardware e versoes (so leitura, nada secreto)
        ci = open("/proc/cpuinfo", errors="replace").read()
        mod = re.search(r"model name\s*:\s*(.+)", ci)
        out.append("CPU: %s \u00b7 %d threads" % ((mod.group(1).strip() if mod else "?")[:50], len(re.findall(r"^processor\s*:", ci, re.M))))
        mi = open("/proc/meminfo").read()
        out.append("RAM: %.1f GB \u00b7 hugepages: %s" % (int(re.search(r"MemTotal:\s*(\d+)", mi).group(1)) / 1048576.0, open("/proc/sys/vm/nr_hugepages").read().strip()))
    except Exception:
        pass
    for m in ("srbminer", "xmrig-new"):
        try:
            mf = open("/hive/miners/%s/h-manifest.conf" % m, errors="replace").read()
            v = re.search(r"^(?:MINER_LATEST_VER|CUSTOM_VERSION)=\"?([0-9][0-9A-Za-z._-]*)", mf, re.M)
            tem = sorted(os.listdir("/hive/miners/%s" % m))[:10] if os.path.isdir("/hive/miners/%s" % m) else []
            out.append("%s: manifesto %s; pastas: %s" % (m, v.group(1) if v else "(sem versao)", ", ".join(re.sub(r"[^A-Za-z0-9._-]", "", x) for x in tem) or "-"))
        except Exception as e:
            out.append("%s: sem leitura (%s)" % (m, type(e).__name__))
    try:
        cj = json.load(open("/home/user/cpu_sw.json"))
        out.append("cpu_sw.json: hs=%s casa=%s" % (cj.get("hs"), cj.get("casa")))
    except Exception:
        out.append("cpu_sw.json: nao existe nesta rig")
    try:   # versao do HiveOS (so leitura; comandos fixos, sem rede)
        import subprocess as _sp
        def _cmd(c):
            r = _sp.run(c, stdin=_sp.DEVNULL, capture_output=True, text=True, timeout=12)
            return (r.stdout or "").strip()
        v = _cmd(["dpkg-query", "-W", "-f=${Version}", "hive"])
        pol = _cmd(["apt-cache", "policy", "hive"]).splitlines()
        inst = [x.split(":", 1)[1].strip() for x in pol if x.strip().startswith("Installed:")]
        cand = [x.split(":", 1)[1].strip() for x in pol if x.strip().startswith("Candidate:")]
        out.append("HiveOS: pacote %s; instalado %s; candidato (cache local) %s; kernel %s" % (re.sub(r"[^A-Za-z0-9.~+@-]", "", v)[:30] or "?", (inst or ["?"])[0][:30], (cand or ["?"])[0][:30], _cmd(["uname", "-r"])[:30]))
    except Exception as e:
        out.append("HiveOS: sem leitura (%s)" % type(e).__name__)
    try:   # guarda de carteiras: so leitura (processo e quem o supervisiona)
        import subprocess as _sp2
        pr = _sp2.run(["pgrep", "-f", "-a", "guarda_carteiras"], stdin=_sp2.DEVNULL, capture_output=True, text=True, timeout=8).stdout.strip().splitlines()
        us = _sp2.run(["systemctl", "list-units", "--all", "--no-legend", "--plain", "--no-pager"], stdin=_sp2.DEVNULL, capture_output=True, text=True, timeout=12).stdout.splitlines()
        us = [x.split()[0] for x in us if "guarda" in x.lower()]
        out.append("guarda: %d processo(s) (%s); unidades: %s" % (len(pr), ", ".join(re.sub(r"[^A-Za-z0-9._/ -]", "", x)[:60] for x in pr[:2]), ", ".join(us) or "nenhuma"))
    except Exception as e:
        out.append("guarda: sem leitura (%s)" % type(e).__name__)
    try:   # trocador de moeda do CPU: pastas de perfis (a guarda de carteiras le) e ultimas linhas do log proprio (so texto do trocador)
        out.append("perfis: %s" % ", ".join(sorted(re.sub(r"[^A-Za-z0-9._-]", "", x) for x in os.listdir("/home/user/perfis"))[:8]))
    except Exception:
        out.append("perfis: (sem pasta)")
    try:
        ll = open("/home/user/cpu_sw.log", errors="replace").read().splitlines()[-4:]
        out.append("cpu_sw.log: " + " | ".join(re.sub(r"[^\x20-\x7e]", "", x)[:110] for x in ll if "://" not in x and "token" not in x.lower()))
    except Exception:
        out.append("cpu_sw.log: nao existe")
    d = "/hive/miners"
    try:
        out.append("minerador srbminer instalado: %s; custom: %s" % ("sim" if glob.glob(d + "/srbminer*") else "nao", ", ".join(sorted(x.split("/")[-1] for x in glob.glob(d + "/custom/*") if "." not in x.split("/")[-1]))[:80] or "nenhum"))
    except Exception:
        pass
    return "\n".join(out)[:3500]

def _info_texto(tipo):
    if tipo == "chaves": return coleta_chaves()
    if tipo == "auditoria": return coleta_aud()
    return coleta_oc() if tipo == "oc" else (coleta_sis() if tipo == "sis" else coleta_log())

def cmd_info(txt):
    """Lado do bot central (Rig 1): /oc ou /sis [rig1|rig2|rig3|todas]. Rig 1 responde na hora; as outras recebem um pedido por ntfy."""
    import urllib.request
    p = txt.strip().split()
    tipo = p[0].lstrip("/").split("@")[0].lower() if p else ""
    if tipo not in INFO_TIPOS:
        return "Uso: /oc, /sis ou /log [rig1|rig2|rig3|bancada|todas] (/auditoria [cpu] ou /auditoria ver arquivo ini fim, so na Rig 1; /chaves [rig])"
    if tipo == "auditoria":   # so a Rig 1 (onde ficam o bot e o calibrador); opcao 'cpu' mostra o calculo da receita das CPUs
        if len(p) >= 5 and p[1].lower() == "ver" and p[3].isdigit() and p[4].isdigit():
            return "Rig 1:\n" + coleta_ver(p[2].lower(), int(p[3]), int(p[4]))
        return "Rig 1:\n" + coleta_aud(p[1].lower() if len(p) > 1 and p[1].lower() == "cpu" else "")
    alvo = (p[1].lower() if len(p) > 1 else "todas")
    if alvo not in ("rig1", "rig2", "rig3", "bancada", "todas"):
        return "Rig invalida. Use rig1, rig2, rig3, bancada ou todas."
    out = []
    if alvo in ("rig1", "todas"):
        out.append("Rig 1:\n" + _info_texto(tipo))
    pedidas = [r for r in ("rig2", "rig3", "bancada") if alvo in (r, "todas")]
    top = _info_topico()
    for r in pedidas:
        try:
            corpo = json.dumps({"p": tipo, "para": ("Bancada" if r == "bancada" else "Rig " + r[-1]), "id": int(time.time() * 1000), "ate": int(time.time()) + 600}).encode()
            urllib.request.urlopen(urllib.request.Request("https://ntfy.sh/%s-cmd" % top, data=corpo, method="POST"), timeout=15).read()
        except Exception:
            out.append("%s: nao consegui enviar o pedido (sem internet no ntfy?)." % r.replace("rig", "Rig ").replace("bancada", "Bancada"))
            pedidas = [x for x in pedidas if x != r]
    if pedidas:
        out.append("Pedi para %s. A resposta chega aqui em 1 a 2 minutos." % ", ".join(r.replace("rig", "Rig ").replace("bancada", "Bancada") for r in pedidas))
    return "\n\n".join(out)

def _aviso_sem_canal(env_enviar):
    """Sem a chave do canal de pedidos a rig nao responde /oc /sis /log: avisa 1x por dia no Telegram (em vez de ficar muda)."""
    try:
        import notifica
        env_enviar = env_enviar or enviar
        dia = time.strftime("%Y-%m-%d")
        f = "/home/user/info_aviso.json"
        try:
            if json.load(open(f)).get("dia") == dia:
                return
        except Exception:
            pass
        json.dump({"dia": dia}, open(f, "w"))
        env_enviar("\u26a0\ufe0f %s: os comandos /oc, /sis e /log n\u00e3o funcionam nesta rig porque falta a chave do canal de pedidos. A rig segue minerando normalmente; \u00e9 s\u00f3 a leitura por comando." % notifica.rig())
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
            _aviso_sem_canal(enviar)
            return []
        import urllib.request, notifica
        meu = notifica.rig().split(" ")[0:2]
        meu = " ".join(meu)
        if not (meu.startswith("Rig ") and meu[4:5].isdigit()):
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
            enviar("[%s] %s" % (meu, "/" + j["p"] + "\n" + txt))
    except Exception:
        pass
    return []


# ---- auto-religar: minerador parado ha mais de 5 min (sem tela 'miner' e sem teste do atualizador) ----
_aut = {"desde": None, "ult": 0, "n": 0}
AUT_ESPERA, AUT_INTERVALO = 300, 1800

def religar_msgs(agora):
    """Se nao ha nenhum minerador rodando por >5 min e o atualizador nao esta em teste, le o log e roda 'miner start'. Max 1x/30 min, 3x/dia."""
    out = []
    try:
        if float(open("/proc/uptime").read().split()[0]) < 900:
            return out
        rod = _sh("screen -ls 2>/dev/null | grep -c -E '[0-9]+\\.(miner|xmrig|custom|srbminer)'", 8).strip()
        em_teste = _sh("pgrep -f 'vigia_versoes.py|teste_miners.py|rigs_update.py' | head -n1", 8).strip()
        parado = (rod in ("", "0")) and not em_teste and not os.path.exists("/tmp/miner_stop_manual")
        if not parado:
            _aut["desde"] = None
            return out
        if _aut["desde"] is None:
            _aut["desde"] = agora
            return out
        try:   # logo depois do atualizador de mineradores (estado mexido ha <15 min) espera so 90 s
            esp = 90 if agora - os.path.getmtime("/home/user/vigia_estado.json") < 900 else AUT_ESPERA
        except Exception:
            esp = AUT_ESPERA
        if agora - _aut["desde"] < esp or agora - _aut["ult"] < AUT_INTERVALO:
            return out
        if time.strftime("%Y%m%d", time.localtime(agora)) != _aut.get("dia"):
            _aut["dia"] = time.strftime("%Y%m%d", time.localtime(agora)); _aut["n"] = 0
        if _aut["n"] >= 3:
            return out
        _aut["ult"] = agora; _aut["n"] += 1
        ult = " ".join(_sh("ls -t /var/log/miner/*/*.log 2>/dev/null | head -n1 | xargs -r tail -n 3", 8).split())[-160:]
        _sh("systemd-run --scope --quiet miner start </dev/null >/tmp/religar.out 2>&1", 60)
        out.append("\U0001F7E0 Nenhum minerador rodando h\u00e1 %d min. Li o log (%s) e rodei 'miner start'. Vou conferir se voltou." % ((agora - _aut["desde"]) // 60, ult or "sem log"))
        _aut["desde"] = None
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

def main():
    v = Vigia()
    while True:
        for m in v.passo(ler(), time.time()):
            enviar(m)
        dm = disco_msg(time.time())
        if dm:
            enviar(dm)
        for sm in sistema_msgs(time.time()) + xid_passo(time.time()) + resgate_msgs(time.time()) + info_passo(time.time()) + religar_msgs(time.time()):
            enviar(sm)
        try:
            import hive_mirror, importlib
            _mt = os.path.getmtime(hive_mirror.__file__)
            if globals().setdefault("_HMT", _mt) != _mt:
                importlib.reload(hive_mirror); globals()["_HMT"] = _mt
            hive_mirror.passo()
        except Exception:
            pass
        try:
            if os.path.exists("/home/user/central_bot.py"):
                import prl_registro
                prl_registro.passo()
        except Exception:
            pass
        time.sleep(60)

if __name__ == "__main__":
    main()
