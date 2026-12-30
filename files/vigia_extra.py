#!/usr/bin/env python3
# Vigia extra (so avisa, nao mexe em nada): minerador reiniciando em loop
# (v5: erro Xid -> reinicia minerador e, se nao voltar, a rig; Rig 2 resgata a Rig 1 pela tomada)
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
            ult = " ".join(_sh("ls -t /var/log/miner/*/*.log 2>/dev/null | head -n1 | xargs -r tail -n 3", 8).split())[-160:]
            _sh("miner restart </dev/null >/tmp/xid_restart.out 2>&1", 90)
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
        if agora - _aut["desde"] < AUT_ESPERA or agora - _aut["ult"] < AUT_INTERVALO:
            return out
        if time.strftime("%Y%m%d", time.localtime(agora)) != _aut.get("dia"):
            _aut["dia"] = time.strftime("%Y%m%d", time.localtime(agora)); _aut["n"] = 0
        if _aut["n"] >= 3:
            return out
        _aut["ult"] = agora; _aut["n"] += 1
        ult = " ".join(_sh("ls -t /var/log/miner/*/*.log 2>/dev/null | head -n1 | xargs -r tail -n 3", 8).split())[-160:]
        _sh("miner start </dev/null >/tmp/religar.out 2>&1", 60)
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
        for sm in sistema_msgs(time.time()) + xid_passo(time.time()) + resgate_msgs(time.time()) + religar_msgs(time.time()):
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
