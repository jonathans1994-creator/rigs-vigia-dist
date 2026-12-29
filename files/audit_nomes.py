#!/usr/bin/env python3
"""Auditoria somente-leitura: acha nomes usados e nunca definidos (tipo o bug 'comando' sumido).
Uso: python3 audit_nomes.py arquivo.py [...]   (stdlib apenas; nao executa nem altera nada)"""
import ast, builtins, sys

def definidos_modulo(tree):
    nomes = set(dir(builtins)) | {"__file__", "__name__", "__doc__"}
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            nomes.add(n.name)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            nomes.add(n.id)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                nomes.add((a.asname or a.name).split(".")[0])
        elif isinstance(n, ast.ExceptHandler) and n.name:
            nomes.add(n.name)
        elif isinstance(n, ast.arg):
            nomes.add(n.arg)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            nomes.update(n.names)
    return nomes

def checar(caminho):
    try:
        src = open(caminho, encoding="utf-8").read()
        tree = ast.parse(src, caminho)
    except SyntaxError as e:
        return ["%s:%s ERRO DE SINTAXE: %s" % (caminho, e.lineno, e.msg)]
    except Exception as e:
        return ["%s: nao consegui ler (%s)" % (caminho, type(e).__name__)]
    if any(isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names) for n in ast.walk(tree)):
        return []
    ok = definidos_modulo(tree)
    achados = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in ok:
            achados.append("%s:%d nome nao definido: %s" % (caminho, n.lineno, n.id))
    return sorted(set(achados))

if __name__ == "__main__":
    total = 0
    for c in sys.argv[1:]:
        for a in checar(c):
            print(a); total += 1
    print("arquivos:", len(sys.argv) - 1, "| achados:", total)
