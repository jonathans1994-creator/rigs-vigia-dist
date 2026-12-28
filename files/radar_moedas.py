#!/usr/bin/env python3
"""Radar de moedas novas (so avisa no Telegram; nao muda nada nas rigs).
Roda 1x por dia na Rig 1: 1 consulta a lista de moedas do WhatToMine (limite da API: 3000/mes).
- 1a execucao: so memoriza as moedas que ja existem (sem avisar).
- depois: avisa quando aparece moeda NOVA (fora de teste/atrasada) e diz se algum minerador seu ja roda o algoritmo.
Uso: radar_moedas.py [--teste]   (--teste so imprime, nao avisa nem grava)"""
import json, os, sys, time, urllib.request

PASTA = os.environ.get("RADAR_DIR", "/home/user")
ARQ = os.path.join(PASTA, "radar_moedas.json")
API = "https://whattomine.com/api/v1/coins"
sys.path.insert(0, PASTA)

# algoritmo (nome no WhatToMine) -> quem ja minera / suporta nas suas rigs
CONHECIDOS = {
    "RandomX": "xmrig (CPU de todas as rigs)",
    "MoneroRandomX": "xmrig (CPU de todas as rigs)",
    "KeryxHashH6": "supr / fckhash (3070, 3060 Ti)",
    "Pearl": "fl4shminer / SRBMiner (PRL)",
    "Blake3": "SRBMiner",
    "Blake3DCR": "SRBMiner (RX 580 / 3070)",
    "ProgPowZ": "WildRig / SRBMiner",
    "QPoW": "WildRig (QUAN na RX 580)",
    "Xelis": "SRBMiner (Xelis nas CPUs)",
}


# Outras fontes (so avisam quando surge um item NOVO; a 1a leitura so memoriza). nome -> (url, regex do item, link base)
FONTES = {
    "hashrate.no (moedas)": ("https://hashrate.no/coins", r"href=.[/]coins/([A-Za-z0-9._-]{2,20})", "https://hashrate.no/coins/"),
    # Juliano Caju: pagina unica de "Mineracao e Informacoes Tecnicas" (moedas, pools, flightsheets) + menu de tutoriais.
    # Aviso = link NOVO na pagina (moeda/tutorial novo). Ignora arquivos estaticos (css/js/imagens/feeds).
    "Juliano Caju (tutoriais)": ("https://www.julianocaju.com.br/tutoriais/", r"href=.?(https?://[^\"'\s>#]+)", ""),
}


IGNORA = __import__("re").compile(r"\.(css|js|png|jpe?g|gif|webp|svg|ico|woff2?|ttf|xml|json)(\?|$)|wp-(content|includes|json)|/feed|xmlrpc|gmpg\.org|w\.org|googleapis|gstatic|google-analytics|googletagmanager", 0)


def pagina(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "text/html,application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read(3000000).decode("utf-8", "replace")


def novos_das_fontes(estado, teste):
    """devolve (linhas_de_aviso, novo_estado). Falha de uma fonte nao derruba as outras."""
    import re
    avisos, novo = [], dict(estado)
    for nome, (url, rx, base) in FONTES.items():
        try:
            itens = sorted(set(i.rstrip("/") for i in re.findall(rx, pagina(url)) if not IGNORA.search(i)))
        except Exception as e:
            print("radar: fonte %s falhou (%s)" % (nome, type(e).__name__))
            continue
        if len(itens) < 5:   # pagina mudou ou veio incompleta: nao confia
            print("radar: fonte %s com poucos itens (%d), ignorei" % (nome, len(itens)))
            continue
        antes = estado.get(nome)
        if antes is not None:
            for it in [i for i in itens if i not in set(antes)][:8]:
                avisos.append(("- %s: %s (%s%s)" % (nome, it, base, it)) if base else ("- %s: novo link %s" % (nome, it)))
        novo[nome] = sorted(set(antes or []) | set(itens))
    return avisos, novo


def buscar():
    req = urllib.request.Request(API, headers={"Authorization": "Token " + os.environ.get("WTM_TOKEN", ""), "User-Agent": "curl/8.5.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.load(r)
    if not isinstance(d, list) or not d:
        raise RuntimeError("resposta inesperada")
    return d


def fmt_mc(v):
    try:
        v = float(v)
    except Exception:
        return "?"
    return ("US$ %.1f mi" % (v / 1e6)) if v >= 1e6 else ("US$ %.0f mil" % (v / 1e3))


def main(argv):
    teste = "--teste" in argv
    try:
        moedas = buscar()
    except Exception as e:
        print("radar: falha ao consultar (%s)" % type(e).__name__)
        return 1
    atual = {str(c["id"]): {"tag": c.get("tag"), "algo": c.get("algorithm")} for c in moedas if c.get("id") is not None}
    try:
        antigo = json.load(open(ARQ))
    except Exception:
        antigo = None
    if antigo is None:
        print("radar: primeira execucao, memorizei %d moedas" % len(atual))
        if not teste:
            json.dump({"vistas": atual, "fontes": novos_das_fontes({}, False)[1], "t": int(time.time())}, open(ARQ, "w"))  # (tudo o que existe hoje conta como "ja visto")
        return 0
    vistas = antigo.get("vistas", {})
    fontes_av, fontes_novo = novos_das_fontes(antigo.get("fontes", {}), teste)
    novas = [c for c in moedas if str(c.get("id")) not in vistas]
    avisar = [c for c in novas if not c.get("testing") and not c.get("lagging")]
    linhas = []
    for c in avisar[:8]:
        algo = c.get("algorithm") or "?"
        suporte = CONHECIDOS.get(algo)
        linhas.append("- %s (%s) · algoritmo %s · valor de mercado %s · %s"
                      % (c.get("name") or c.get("tag"), c.get("tag"), algo, fmt_mc(c.get("market_cap")),
                         ("seus mineradores ja rodam: " + suporte) if suporte else "nenhum minerador seu roda esse algoritmo ainda"))
    if linhas or fontes_av:
        msg = "\U0001F50E Novidade no radar de moedas:\n" + "\n".join((["WhatToMine:"] + linhas) if linhas else []) + ("\n" if linhas and fontes_av else "") + "\n".join(fontes_av) + "\nSo aviso; nao mexi em nada. Se quiser, comparo o rendimento nas suas placas."
        print(msg)
        if not teste:
            try:
                import notifica
                notifica.enviar(msg)
            except Exception as e:
                print("sem envio:", type(e).__name__)
                return 1  # nao grava: tenta de novo amanha
    else:
        print("radar: sem moeda nova (%d no total)" % len(atual))
    if not teste:
        vistas.update({k: v for k, v in atual.items() if k not in {str(c.get("id")) for c in moedas if c.get("testing") or c.get("lagging")}})
        json.dump({"vistas": vistas, "fontes": fontes_novo, "t": int(time.time())}, open(ARQ, "w"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
