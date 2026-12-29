# Ajustes assinados (patches)

`patches/*.json` = trocas de texto exato em arquivos das rigs. O campo `rigs` guarda so uma etiqueta (hash do nome da rig).
Inventario e dados de cada rig ficam fora deste repositorio publico (privado, com o dono).

Regras de seguranca (impostas pela PROPRIA rig, nao pelo repositorio):
- so vale se estiver no manifesto assinado (ed25519) e o SHA-256 do JSON conferir;
- so mexe em arquivos de uma lista fixa na rig; texto antigo tem de aparecer exatamente 1 vez;
- texto novo nao pode usar rede, shell, base64, exec/eval etc.; arquivo novo tem de compilar;
- nao aplica com minerador carregando (<10 min); reinicia so o servico do arquivo; volta atras se nao subir;
- tem validade e lista de rigs; `touch /home/user/patch_off` na rig desliga tudo;
- a rig avisa no Telegram quando um arquivo muda fora do atualizador (so o nome do arquivo).
