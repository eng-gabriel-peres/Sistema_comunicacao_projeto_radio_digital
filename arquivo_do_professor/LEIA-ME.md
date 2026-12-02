# Arquivo do professor

Esta pasta guarda o arquivo que o professor entrega para transmitir. Pode ser de qualquer tipo: o criptografado, um `.txt`, um `.bin`, uma imagem. O TX fatia o arquivo em pedaços de 128 bytes, e o último é completado com zeros. Um `.txt` só com linhas de 128 bytes em hexadecimal (o formato do enunciado) vira um pacote por linha.

Como colocar o arquivo aqui, sem deixá-lo solto na área de trabalho:

- No painel (`painel.bat`), página **Arquivo do professor**: arraste o arquivo para a caixa tracejada, ou clique em **Escolher no computador**. O painel copia o arquivo para esta pasta e já o deixa escolhido.
- Ou clique em **Abrir a pasta** e cole o arquivo aqui. O mais novo da pasta é o usado, a menos que outro seja escolhido na lista.

**No RX:** coloque nesta pasta a mesma cópia que o TX transmite. O painel descobre sozinho qual arquivo foi transmitido, refaz o arquivo com os pacotes que chegaram e confere pedaço por pedaço. O resultado mostra "idêntico ao original" e oferece o arquivo recuperado para baixar.

Os arquivos desta pasta não vão para o git (só este LEIA-ME vai). Cada PC recebe o arquivo do próprio professor.
