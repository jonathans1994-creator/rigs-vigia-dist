#!/usr/bin/env python3
# exaustor.py - controle automatico dos exaustores da sala da casa (Rig 1 + Rig 3).
# Chamado 1x por minuto pelo bot central (tick). Roda SO na RigCasa3070 (tem as chaves das tomadas em /home/user/.env;
# nenhuma chave, id ou nome de conta fica neste arquivo).
# Sala = placas de VIDEO (GPU) da Rig 1 e da Rig 3; CPU nao entra na regra (so e registrada).
# Niveis: 0 = tudo desligado | 1 = so o "exaustor 2" (tira o ar) | 2 = emergencia: "exaustor 1" (puxa) + "exaustor 2".
import json, os, socket, time

VERSAO = "3"
H = "/home/user/"
HIST = H + "central/hist.jsonl"
EST = H + "exaustor_estado.json"
LOG = H + "exaustor_log.jsonl"
HISTORICO = H + "exaustor_testes.jsonl"
IDS = H + "exaustor_ids.json"
RIG = "RigCasa3070"
CASA = ("rig1", "rig3")
NOME = {"saida": "exaustor 2", "entrada": "exaustor 1"}
PADRAO = {"liga": 70, "desliga": 62, "emerg": 78, "volta_emerg": 72, "min_on": 15, "min_on_emerg": 30,
          "janela_quente": 15, "trava_max_h": 168, "emerg_max_h": 2, "velho_min": 6, "alerta_max": 82,
          "teste_min": 15, "teste_abort": 80, "pausa_manual_min": 60}
_AGORA = [None]


def agora():
    return _AGORA[0] if _AGORA[0] is not None else time.time()


def hhmm(t=None):
    return time.strftime("%H:%M", time.gmtime((t if t is not None else agora()) - 10800))   # horario de Brasilia


def carregar_env():
    try:
        for l in open(H + ".env"):
            l = l.strip()
            if "=" in l and not l.startswith("#"):
                k, v = l.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except OSError:
        pass


class Tuya:
    def __init__(self):
        self.ids, self.ts = {}, 0

    def _ids(self):
        if self.ids and time.time() - self.ts < 86400:
            return self.ids
        try:
            c = json.load(open(IDS))
            if time.time() - c.get("ts", 0) < 86400 and c.get("ids"):
                self.ids, self.ts = c["ids"], c["ts"]
                return self.ids
        except (OSError, ValueError):
            pass
        import tuya_watts2 as t
        r = t._req("GET", "/v1.0/iot-01/associated-users/devices", t.token())
        self.ids = dict((str(d.get("name")), d["id"]) for d in (r.get("result") or {}).get("devices") or [])
        self.ts = time.time()
        try:
            json.dump({"ts": self.ts, "ids": self.ids}, open(IDS, "w"))   # arquivo so na rig
            os.chmod(IDS, 0o600)
        except OSError:
            pass
        return self.ids

    def estado(self, nome):
        import tuya_watts2 as t
        i = self._ids().get(nome)
        if not i:
            return None
        st = t.ler(i)
        return bool(st.get("switch_1")) if "switch_1" in st else None

    def definir(self, nome, ligar):
        import tomada
        i = self._ids().get(nome)
        if not i:
            return False
        j = tomada.post("/v1.0/devices/%s/commands" % i, {"commands": [{"code": "switch_1", "value": bool(ligar)}]})
        return bool(j.get("success"))

    def lista(self):
        import tuya_watts2 as t
        out = []
        for n, i in sorted(self._ids().items()):
            try:
                st = t.ler(i)
                out.append((n, ("ligada" if st.get("switch_1") else "desligada") if "switch_1" in st else "?"))
            except Exception:
                out.append((n, "sem leitura"))
        return out


NUVEM = Tuya()


# ---------- arquivos ----------
def ler_est():
    try:
        e = json.load(open(EST))
    except (OSError, ValueError):
        e = {}
    e.setdefault("cfg", {})
    e.setdefault("acoes", [])
    e.setdefault("modo", "pausa")   # nasce em pausa: so age depois de /exaustor teste ou /exaustor auto
    return e


def salvar_est(e):
    tmp = EST + ".tmp"
    with open(tmp, "w") as f:
        json.dump(e, f)
    os.replace(tmp, EST)


def cfg_de(e):
    c = dict(PADRAO)
    c.update(e.get("cfg") or {})
    return c


def log_linha(d):
    try:
        with open(LOG, "a") as f:
            f.write(json.dumps(d, separators=(",", ":")) + "\n")
        if os.path.getsize(LOG) > 2500000:
            ls = open(LOG).read().splitlines()[-4000:]
            open(LOG + ".tmp", "w").write("\n".join(ls) + "\n")
            os.replace(LOG + ".tmp", LOG)
    except OSError:
        pass


def ler_log(ini, fim):
    out = []
    try:
        for l in open(LOG):
            try:
                d = json.loads(l)
            except ValueError:
                continue
            if ini <= d.get("t", 0) <= fim:
                out.append(d)
    except OSError:
        pass
    return out


def avisar(txt):
    try:
        import notifica
        notifica.enviar(txt)
    except Exception:
        pass


def anota(e, txt):
    e["acoes"] = (e.get("acoes") or [])[-19:] + [[int(agora()), txt]]


# ---------- leitura das temperaturas ----------
def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _lista(x):
    if isinstance(x, (list, tuple)):
        return [v for v in (_num(i) for i in x) if v is not None]
    v = _num(x)
    return [v] if v is not None else []


def amostras():
    ult = {}
    try:
        with open(HIST, "rb") as f:
            f.seek(0, 2)
            n = f.tell()
            f.seek(max(0, n - 120000))
            linhas = f.read().decode("utf-8", "ignore").splitlines()
    except OSError:
        return ult
    for l in linhas:
        try:
            s = json.loads(l)
        except ValueError:
            continue
        r = s.get("rig")
        if r in CASA and s.get("t", 0) >= ult.get(r, {}).get("t", 0):
            ult[r] = s
    return ult


def sala(am, cfg):
    """(T da sala = maior GPU das rigs da casa com dado novo, detalhes) ; T None se nao ha dado confiavel."""
    d = {"gpu": {}, "cpu": {}, "fan": {}, "w": 0.0, "idade": {}}
    t_all = []
    for r in CASA:
        s = am.get(r)
        if not s:
            continue
        idade = agora() - s.get("t", 0)
        d["idade"][r] = int(idade)
        if idade > cfg["velho_min"] * 60:
            continue
        g = [x for x in _lista(s.get("temp")) if 0 < x < 130]
        if g:
            d["gpu"][r] = max(g)
            t_all.append(max(g))
        c = _lista(s.get("cpu_temp"))
        if c:
            d["cpu"][r] = max(c)
        f = _lista(s.get("fan"))
        if f:
            d["fan"][r] = sum(f) / len(f)
        w = _num(s.get("w_parede"))
        if w:
            d["w"] += w
    return (max(t_all) if t_all else None), d


# ---------- regra ----------
def alvo(e, cfg, T):
    n, t = e.get("nivel", 0), agora()
    if T is None:
        return max(n, 1), "sem leitura das placas (liguei por seguranca)"
    if T >= cfg["emerg"]:
        return 2, "emergencia: placas em %d C" % T
    if n == 2:
        if t - e.get("desde", 0) < cfg["min_on_emerg"] * 60:
            return 2, "emergencia: segurando %d min" % cfg["min_on_emerg"]
        if t - e.get("desde", 0) >= cfg["emerg_max_h"] * 3600:   # so a emergencia (1+2) tem limite de tempo
            return 1, "limite de %d h da emergencia: volto so ao exaustor 2" % cfg["emerg_max_h"]
        if T > cfg["volta_emerg"]:
            return 2, "ainda quente (%d C)" % T
        return 1, "esfriou (%d C): volto so ao exaustor 2" % T
    if n == 0:
        if T >= cfg["liga"]:
            return 1, "placas em %d C (limite %d)" % (T, cfg["liga"])
        return 0, ""
    if t < e.get("trava_ate", 0):
        return 1, "travado ate %s (voltou quente)" % hhmm(e["trava_ate"])
    if t - e.get("desde", 0) < cfg["min_on"] * 60:
        return 1, "tempo minimo ligado"
    if T <= cfg["desliga"]:
        return 0, "placas em %d C (desligo abaixo de %d)" % (T, cfg["desliga"])
    return 1, ""


def voltou_quente(e, cfg, T):
    """Desligou e subiu de novo ao mesmo nivel do disparo em poucos minutos -> trava por horas (1h, 2h, 4h)."""
    t = agora()
    if e.get("nivel", 0) != 0 or T is None or not e.get("desl_em"):
        return
    if t - e["desl_em"] >= 3600:
        e["trava_n"] = 0
    if T >= cfg["liga"] and t - e["desl_em"] <= cfg["janela_quente"] * 60 and not e.get("trava_marc"):
        h = min(int(e.get("trava_n", 0)) + 1, cfg["trava_max_h"])   # 1 h, 2 h, 3 h... sempre de 1 em 1 hora
        e["trava_ate"] = t + h * 3600
        e["trava_n"] = int(e.get("trava_n", 0)) + 1
        e["trava_marc"] = True
        anota(e, "voltou quente: travado %d h" % h)
        avisar("Exaustor: desliguei e as placas voltaram a %d C em menos de %d min. Vou ligar e NAO desligar por %d h (ate %s)."
               % (T, cfg["janela_quente"], h, hhmm(e["trava_ate"])))


def aplicar(e, nivel, motivo, estados):
    """Liga/desliga as tomadas para o nivel; confere e avisa."""
    quer = {"saida": nivel >= 1, "entrada": nivel >= 2}
    ok = True
    for k in ("saida", "entrada"):
        if estados.get(k) is not quer[k]:
            e["cmd_ts"] = int(agora())   # so marca quando de fato manda comando (senao nunca se percebe mao na tomada)
            try:
                ok = NUVEM.definir(NOME[k], quer[k]) and ok
            except Exception as ex:
                ok = False
                e["erro"] = type(ex).__name__
    antes = e.get("nivel", 0)
    e["nivel"] = nivel
    if nivel != antes:
        e["desde"] = int(agora())
        e["leitura_ts"] = 0   # confere de verdade no proximo ciclo
        if nivel == 0:
            e["desl_em"] = int(agora())
            e["trava_marc"] = False
        if antes == 0:
            e["trava_marc"] = False
        txt = {0: "Exaustores desligados", 1: "Exaustor 2 (tira o ar) ligado", 2: "EMERGENCIA: exaustor 1 e 2 ligados"}[nivel]
        anota(e, txt + " - " + motivo)
        avisar("%s%s%s" % ("\U0001F6A8 " if nivel == 2 else "", txt, (" - " + motivo) if motivo else ""))
    if not ok:
        if agora() - e.get("alerta_falha", 0) > 3600:
            e["alerta_falha"] = int(agora())
            avisar("\U0001F6A8 Exaustor: a tomada nao obedeceu o comando. Confira o aplicativo.")
    return ok


# ---------- teste A/B ----------
def _med(ls):
    ls = [x for x in ls if x is not None]
    return sum(ls) / len(ls) if ls else None


def estat_fase(ini, fim):
    L = ler_log(fim - 600, fim)
    if not L:
        return None
    return {"T": _med([d.get("T") for d in L]), "Tmax": max([d.get("T") or 0 for d in L]),
            "r1": _med([d.get("g1") for d in L]), "r3": _med([d.get("g3") for d in L]),
            "c1": _med([d.get("c1") for d in L]), "c3": _med([d.get("c3") for d in L]),
            "fan": _med([_med([d.get("f1"), d.get("f3")]) for d in L]), "w": _med([d.get("w") for d in L])}


def _f(x, casas=1):
    return "-" if x is None else ("%." + str(casas) + "f") % x


def _frase(g1, g2):
    a = "Exaustor 2 baixou %s C" % _f(g1) if g1 >= 0 else "Exaustor 2: placas ficaram %s C mais quentes" % _f(-g1)
    b = "ligar o 1 junto baixou mais %s C" % _f(g2) if g2 >= 0 else "ligar o 1 junto deixou %s C mais quente" % _f(-g2)
    return a + "; " + b + "."


def recomendar(res):
    """res = [A(tudo off), B(so 2), C(1+2)] com estatisticas."""
    if len(res) < 3 or any(r is None or r.get("T") is None for r in res):
        return "Teste incompleto: sem numeros suficientes."
    A, B, C = res[0]["T"], res[1]["T"], res[2]["T"]
    g1, g2 = A - B, B - C
    fa, fb, fc = [r.get("fan") for r in res]
    L = ["Placas (media dos ultimos 10 min de cada fase): tudo off %s | so exaustor 2 %s | os dois %s C" % (_f(A), _f(B), _f(C))]
    if None not in (fa, fb, fc):
        L.append("Ventoinhas das placas: %s | %s | %s %%" % (_f(fa, 0), _f(fb, 0), _f(fc, 0)))
    cs = [(r.get("c1"), r.get("c3")) for r in res]
    L.append("Processadores Rig 1 / Rig 3 (C): %s | %s | %s" % tuple("%s/%s" % (_f(a, 0), _f(b, 0)) for a, b in cs))
    L.append(_frase(g1, g2))
    if g1 < 1.0:
        L.append("Hoje o exaustor 2 pouco muda: so vale como seguranca.")
    elif g2 < 1.5:
        L.append("O exaustor 1 junto quase nao ajuda: deixe so para emergencia (e faz barulho).")
    else:
        L.append("O exaustor 1 junto ajuda de verdade: vale como segundo nivel.")
    liga, desl = int(round(A)) - 1, int(round(B)) + 2
    desl = min(desl, liga - 4)
    L.append("Sugestao pelos numeros de hoje: liga a %d C, desliga a %d C, emergencia a %d C." % (liga, desl, int(round(A)) + 8))
    L.append("Vale so para a carga e o calor de hoje: repetir em outro dia.")
    return "\n".join(L)


def passo_teste(e, cfg, T):
    """Devolve (nivel_alvo, motivo) se o teste esta ativo; senao None."""
    t = e.get("teste")
    if not t:
        return None
    if T is not None and T >= cfg["teste_abort"]:
        e["teste"] = None
        anota(e, "teste abortado: placas em %d C" % T)
        avisar("\U0001F6D1 Teste dos exaustores ABORTADO: placas em %d C. Voltei ao automatico." % T)
        return None
    i, dur = t["i"], cfg["teste_min"] * 60
    if agora() - t["ini"] >= dur:
        t["res"].append(estat_fase(t["ini"], t["ini"] + dur))
        r = t["res"][-1]
        nomes = ["tudo desligado", "so exaustor 2", "exaustor 1 + 2"]
        avisar("Teste exaustores, fase %d/3 (%s) pronta: placas %s C (max %s), ventoinha %s %%, CPU %s/%s C."
               % (i + 1, nomes[t["fases"][i]], _f(r and r["T"]), _f(r and r["Tmax"], 0), _f(r and r["fan"], 0),
                  _f(r and r["c1"], 0), _f(r and r["c3"], 0)))
        t["i"] += 1
        t["ini"] = int(agora())
        if t["i"] >= len(t["fases"]):
            txt = recomendar(t["res"])
            e["ultimo_teste"] = {"t": int(agora()), "res": t["res"], "txt": txt}
            guarda_historico(e, t["res"])
            e["teste"] = None
            anota(e, "teste concluido")
            avisar("Teste dos exaustores concluido.\n" + txt)
            d = e.get("diario")
            if t.get("diario") and d and dia_str() >= d.get("ate", ""):
                avisar("Fim da semana de testes dos exaustores.\n" + resumo_semana(e))
            return None
    return t["fases"][t["i"]], "teste A/B (fase %d/3)" % (t["i"] + 1)


# ---------- teste diario ----------
def brt(t=None):
    """Hora de Brasilia (UTC-3, sem horario de verao)."""
    return time.gmtime((agora() if t is None else t) - 3 * 3600)


def dia_str(t=None):
    g = brt(t)
    return "%04d-%02d-%02d" % (g.tm_year, g.tm_mon, g.tm_mday)


def guarda_historico(e, res):
    """Guarda o resultado do teste (so numeros) no estado e num arquivo de historico."""
    reg = {"dia": dia_str(), "t": int(agora()),
           "res": [{k: (round(v, 1) if isinstance(v, float) else v) for k, v in (r or {}).items()} for r in res]}
    e["historico"] = (e.get("historico") or [])[-29:] + [reg]
    try:
        with open(HISTORICO, "a") as f:
            f.write(json.dumps(reg, separators=(",", ":")) + "\n")
    except OSError:
        pass
    return reg


def texto_historico(e):
    H = e.get("historico") or []
    if not H:
        return "Ainda nao ha testes guardados."
    L = ["Testes guardados (placas off | so 2 | 1+2; ventoinha %; ganho do 2; ganho do 1):"]
    for h in H[-10:]:
        r = h.get("res") or []
        if len(r) < 3 or any(not x or x.get("T") is None for x in r):
            L.append("%s: incompleto" % h.get("dia"))
            continue
        A, B, C = r[0]["T"], r[1]["T"], r[2]["T"]
        L.append("%s: %s | %s | %s C; vent %s|%s|%s; 2: %+.1f; 1: %+.1f" % (
            h.get("dia"), _f(A), _f(B), _f(C), _f(r[0].get("fan"), 0), _f(r[1].get("fan"), 0), _f(r[2].get("fan"), 0), A - B, B - C))
    return "\n".join(L)


def resumo_semana(e):
    H = [h for h in (e.get("historico") or []) if len(h.get("res") or []) >= 3 and all(x and x.get("T") is not None for x in h["res"])]
    if len(H) < 2:
        return "Poucos testes completos para resumir (%d)." % len(H)
    n = float(len(H))
    A = sum(h["res"][0]["T"] for h in H) / n
    B = sum(h["res"][1]["T"] for h in H) / n
    C = sum(h["res"][2]["T"] for h in H) / n
    amax = max(h["res"][0].get("Tmax") or 0 for h in H)
    g1 = sum(h["res"][0]["T"] - h["res"][1]["T"] for h in H) / n
    g2 = sum(h["res"][1]["T"] - h["res"][2]["T"] for h in H) / n
    melhor1 = sum(1 for h in H if h["res"][0]["T"] - h["res"][1]["T"] >= 1.0)
    melhor2 = sum(1 for h in H if h["res"][1]["T"] - h["res"][2]["T"] >= 1.5)
    L = ["Resumo de %d testes do meio-dia:" % len(H),
         "Placas (media): tudo off %s | so exaustor 2 %s | os dois %s C (maximo sem exaustor %s)" % (_f(A), _f(B), _f(C), _f(amax, 0)),
         "Exaustor 2 baixou em media %s C (ajudou 1 C ou mais em %d de %d dias)." % (_f(g1), melhor1, len(H)),
         "Ligar o 1 junto mudou %s C na media (ajudou 1,5 C ou mais em %d de %d dias)." % (_f(g2), melhor2, len(H))]
    L.append("Custo: cada exaustor 125 W; 3 kWh por dia ligado 24 h.")
    return "\n".join(L)


def diario_ativo(e):
    d = e.get("diario")
    return bool(d) and dia_str() <= d.get("ate", "")


def tenta_teste_diario(e, cfg, T):
    d = e.get("diario")
    if not d or not diario_ativo(e) or e.get("teste") or e.get("manual_ate"):
        return
    g = brt()
    hoje = dia_str()
    if hoje in (e.get("diario_feito") or []):
        return
    ini = d.get("hora", 12) * 60 + d.get("min", 0)
    agora_min = g.tm_hour * 60 + g.tm_min
    if not (ini <= agora_min < ini + 90):   # janela de 90 min: se faltou luz, ainda tenta depois
        return
    if T is None or T < 50:                  # sem leitura ou rigs paradas: nao vale como teste
        return
    if T >= cfg["teste_abort"] - 6:          # ja esta quente demais para deixar tudo desligado
        return
    e["teste"] = {"fases": [0, 1, 2], "i": 0, "ini": int(agora()), "res": [], "diario": True}
    e["diario_feito"] = (e.get("diario_feito") or [])[-9:] + [hoje]
    anota(e, "teste diario iniciado")
    avisar("Teste diario dos exaustores iniciado (%s). 15 min tudo desligado, 15 min so o 2, 15 min os dois." % hoje)


# ---------- ciclo ----------
def tick():
    if socket.gethostname() != RIG:
        return
    carregar_env()
    e = ler_est()
    cfg = cfg_de(e)
    am = amostras()
    T, det = sala(am, cfg)
    try:
        if "nivel" in e and agora() - e.get("leitura_ts", 0) < 290:   # entre leituras reais, confia no que mandou
            s = {"saida": e["nivel"] >= 1, "entrada": e["nivel"] >= 2}
        else:
            s = {"saida": NUVEM.estado(NOME["saida"]), "entrada": NUVEM.estado(NOME["entrada"])}
            e["leitura_ts"] = int(agora())
    except Exception as ex:
        s = {"saida": None, "entrada": None}
        if agora() - e.get("alerta_nuvem", 0) > 3600:
            e["alerta_nuvem"] = int(agora())
            avisar("\U0001F6A8 Exaustor: nao consegui falar com as tomadas (%s)." % type(ex).__name__)
    leu = s["saida"] is not None and s["entrada"] is not None
    atual = (2 if s["entrada"] else 1 if s["saida"] else 0) if leu else None
    if "nivel" not in e and atual is not None:   # primeira vez: adota o que ja esta ligado (sem mexer)
        e["nivel"], e["desde"] = atual, int(agora())
        anota(e, "controle iniciado com nivel %d" % atual)
    elif leu and atual != e.get("nivel") and agora() - e.get("cmd_ts", 0) > 120 and not e.get("manual_ate"):
        e["nivel"], e["desde"] = atual, int(agora())   # alguem mexeu na tomada: respeita por um tempo
        e["manual_ate"] = int(agora()) + cfg["pausa_manual_min"] * 60
        anota(e, "mexeram na tomada: pausa %d min" % cfg["pausa_manual_min"])
        avisar("Exaustor: vi que a tomada foi mexida na mao (nivel %d). Fico quieto por %d min." % (atual, cfg["pausa_manual_min"]))
    if e.get("manual_ate") and agora() >= e["manual_ate"]:
        e["manual_ate"] = 0
    modo = e.get("modo", "auto")
    emerg_teto = T is not None and T >= cfg["alerta_max"]
    if emerg_teto and agora() - e.get("alerta_teto", 0) > 1800:
        e["alerta_teto"] = int(agora())
        avisar("\U0001F6A8 Placas da sala em %d C mesmo com os exaustores. Veja a sala." % T)
    if modo == "auto" and "nivel" in e and not e.get("manual_ate"):
        tenta_teste_diario(e, cfg, T)
        pt = passo_teste(e, cfg, T)
        if pt is not None:
            n, motivo = pt
        else:
            voltou_quente(e, cfg, T)
            n, motivo = alvo(e, cfg, T)
        if T is None and agora() - e.get("alerta_sem", 0) > 3600:
            e["alerta_sem"] = int(agora())
            avisar("Exaustor: sem leitura das placas da casa ha mais de %d min. Deixei o exaustor 2 ligado." % cfg["velho_min"])
        aplicar(e, n, motivo, s)
    log_linha({"t": int(agora()), "T": T, "g1": det["gpu"].get("rig1"), "g3": det["gpu"].get("rig3"),
               "c1": det["cpu"].get("rig1"), "c3": det["cpu"].get("rig3"), "f1": det["fan"].get("rig1"),
               "f3": det["fan"].get("rig3"), "w": det["w"] or None, "n": e.get("nivel"),
               "s1": s["entrada"], "s2": s["saida"]})
    salvar_est(e)


# ---------- comandos do bot ----------
def texto_status(e, cfg):
    am = amostras()
    T, d = sala(am, cfg)
    n = e.get("nivel")
    L = ["Exaustores da sala da casa (modo %s)" % e.get("modo", "auto")]
    L.append("Sala (placas): %s C | Rig 1: %s | Rig 3: %s" % (_f(T, 0), _f(d["gpu"].get("rig1"), 0), _f(d["gpu"].get("rig3"), 0)))
    L.append("Processadores: Rig 1 %s C | Rig 3 %s C (nao entram na regra)" % (_f(d["cpu"].get("rig1"), 0), _f(d["cpu"].get("rig3"), 0)))
    L.append("Agora: %s" % {0: "tudo desligado", 1: "so exaustor 2 (tira o ar)", 2: "EMERGENCIA, exaustor 1 e 2", None: "?"}.get(n, "?"))
    if e.get("teste"):
        L.append("Teste A/B em andamento: fase %d/3, desde %s" % (e["teste"]["i"] + 1, hhmm(e["teste"]["ini"])))
    if diario_ativo(e):
        L.append("Teste diario: todo dia as %02d:00 ate %s" % (e["diario"].get("hora", 12), e["diario"]["ate"]))
    if e.get("trava_ate", 0) > agora():
        L.append("Travado ligado ate %s (voltou quente)" % hhmm(e["trava_ate"]))
    if e.get("manual_ate"):
        L.append("Pausa manual ate %s" % hhmm(e["manual_ate"]))
    L.append("Regra: liga %d | desliga %d | emergencia %d C | minimo ligado %d min (emerg. %d)"
             % (cfg["liga"], cfg["desliga"], cfg["emerg"], cfg["min_on"], cfg["min_on_emerg"]))
    for t, x in (e.get("acoes") or [])[-5:]:
        L.append("%s %s" % (hhmm(t), x))
    return "\n".join(L)


def texto_dados(e, cfg):
    am = amostras()
    T, d = sala(am, cfg)
    L = ["Dados da Rig 1 (leitura, sem segredos)", "exaustor.py v%s" % VERSAO]
    try:
        for n, st in NUVEM.lista():
            L.append("Tomada %s: %s" % (n, st))
    except Exception as ex:
        L.append("Tomadas: erro %s" % type(ex).__name__)
    for r in CASA:
        L.append("%s: GPU %s C, CPU %s C, ventoinha %s %%, dado de ha %s s" % (r, _f(d["gpu"].get(r), 0), _f(d["cpu"].get(r), 0),
                                                                             _f(d["fan"].get(r), 0), d["idade"].get(r, "?")))
    try:
        L.append("Registro do exaustor: %d linhas" % sum(1 for _ in open(LOG)))
    except OSError:
        L.append("Registro do exaustor: vazio")
    return "\n".join(L)


def comando(txt):
    carregar_env()
    p = (txt or "").strip().split()
    c = p[0].split("@")[0].lower() if p else ""
    a = [x.lower() for x in p[1:]]
    e = ler_est()
    cfg = cfg_de(e)
    if c == "/dados":
        return texto_dados(e, cfg)
    if not a:
        return texto_status(e, cfg)
    if a[0] == "teste":
        if len(a) > 1 and a[1] in ("parar", "cancelar"):
            e["teste"] = None
            salvar_est(e)
            return "Teste cancelado. Voltei ao automatico."
        e["teste"] = {"fases": [0, 1, 2], "i": 0, "ini": int(agora()), "res": []}
        e["modo"] = "auto"
        e["manual_ate"] = 0
        anota(e, "teste A/B iniciado")
        salvar_est(e)
        return ("Teste A/B iniciado: %d min com tudo desligado, %d min so exaustor 2, %d min com os dois. "
                "Aborta sozinho se as placas chegarem a %d C." % (cfg["teste_min"], cfg["teste_min"], cfg["teste_min"], cfg["teste_abort"]))
    if a[0] == "diario":
        sub = a[1] if len(a) > 1 else "status"
        if sub == "off":
            e["diario"] = None
            salvar_est(e)
            return "Teste diario desligado."
        if sub == "on":
            dias = int(a[2]) if len(a) > 2 and a[2].isdigit() and 1 <= int(a[2]) <= 31 else 7
            hora = int(a[3]) if len(a) > 3 and a[3].isdigit() and 0 <= int(a[3]) <= 20 else 12
            ate = dia_str(agora() + (dias - 1) * 86400)
            e["diario"] = {"ate": ate, "hora": hora, "min": 0}
            e["modo"] = "auto"
            salvar_est(e)
            return "Teste diario ligado: todo dia as %02d:00 por %d dias (ate %s). Cada um dura 45 min." % (hora, dias, ate)
        d = e.get("diario")
        if not d:
            return "Teste diario desligado. Para ligar: /exaustor diario on 7"
        return "Teste diario: todo dia as %02d:00 ate %s. Feitos: %s" % (d.get("hora", 12), d.get("ate"), ", ".join(e.get("diario_feito") or []) or "nenhum")
    if a[0] in ("historico", "semana"):
        return texto_historico(e) + ("\n" + resumo_semana(e) if a[0] == "semana" else "")
    if a[0] == "auto":
        e["modo"], e["manual_ate"] = "auto", 0
        salvar_est(e)
        return "Modo automatico ligado."
    if a[0] in ("pausar", "pausa"):
        e["modo"] = "pausa"
        e["teste"] = None
        salvar_est(e)
        return "Automatico em pausa: nao mexo nos exaustores ate voce mandar /exaustor auto."
    if a[0] in ("manual", "nivel") and len(a) > 1 and a[1] in ("0", "1", "2"):
        n = int(a[1])
        e["modo"], e["teste"] = "pausa", None
        s = {"saida": NUVEM.estado(NOME["saida"]), "entrada": NUVEM.estado(NOME["entrada"])}
        aplicar(e, n, "pedido manual", s)
        salvar_est(e)
        return "Nivel %d aplicado. Automatico em pausa (mande /exaustor auto para voltar)." % n
    if a[0] == "limites" and len(a) >= 4:
        try:
            liga, desl, em = int(a[1]), int(a[2]), int(a[3])
        except ValueError:
            return "Use: /exaustor limites 70 62 78"
        if not (40 <= desl < liga < em <= 95):
            return "Numeros fora do normal. Preciso de desliga menor que liga, e liga menor que emergencia (entre 40 e 95)."
        e["cfg"].update({"liga": liga, "desliga": desl, "emerg": em})
        if len(a) >= 5 and a[4].isdigit():
            e["cfg"]["min_on"] = int(a[4])
        if len(a) >= 6 and a[5].isdigit():
            e["cfg"]["min_on_emerg"] = int(a[5])
        salvar_est(e)
        return "Limites salvos: liga %d, desliga %d, emergencia %d C." % (liga, desl, em)
    if a[0] == "resultado":
        u = e.get("ultimo_teste")
        return u["txt"] if u else "Ainda nao houve teste completo."
    return "Use: /exaustor | /exaustor teste | teste parar | auto | pausar | manual 0/1/2 | limites 70 62 78 [min] [min_emerg] | resultado | diario on 7 | diario off | historico | semana"
