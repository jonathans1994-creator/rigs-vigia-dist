# rigs-vigia-dist
Distribuicao publica dos vigias das rigs. NAO contem tokens, carteiras, ids nem senhas (ficam so nas rigs).
Cada rig baixa `manifest.json`, confere o SHA-256 de cada arquivo, compila, troca com backup,
reinicia so o servico do vigia (nunca o minerador) e volta ao anterior se falhar.
Depois de mudar algo em `files/`, rode `python3 build_manifest.py vN`.
