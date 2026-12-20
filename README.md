# Tennis Video IA

Transforma o vídeo inteiro de um jogo de tênis amador em vídeos curtos: só os pontos, os melhores lances, com placar de TV na tela, filtros de cor e até no formato vertical para Reels/Shorts.

Para Windows 10 e 11. Grátis e de código aberto.

## ⬇️ Baixar

**[Baixe o instalador na página de Releases](../../releases/latest)**: é o arquivo `TennisVideoIA-Instalador-x.x.exe`.

> **Vai aparecer uma tela azul do Windows ("O Windows protegeu o computador").**
> Isso acontece com todo programa que não tem um certificado pago, não é vírus.
> Clique em **Mais informações** → **Executar assim mesmo**.

A instalação não pede senha de administrador e cria um atalho na área de trabalho.

## O que ele faz

- **Marcar pontos**: você assiste o jogo e marca cada ponto com o teclado (quem ganhou, faltas, let, destaques). O placar vai sendo contado sozinho: games, sets, tiebreak.
- **IA de pontos**: sugere onde estão os pontos pelo som da bola e pelo movimento na imagem. Você só confirma. Ela aprende com os jogos que você já marcou (aba **IA → Treinar**).
- **Lances e tags**: marque jogadas com **B** e dê tags ("lob", "rede", "engraçado"…) para gerar vídeos só com elas.
- **Gerar vídeo**: todos os pontos, só os destaques, só os lances de uma tag, os mais longos… com placar estilo TV, filtros de cor (saibro, cinema, P&B…) e qualidade leve para o WhatsApp.
- **Vídeo vertical (9:16)**: a câmera segue o jogador ou a bola. Na primeira vez o app baixa um pacote extra de IA (≈3 GB com placa NVIDIA, ≈700 MB sem).
- **Estatísticas**: imagem pronta para mandar no grupo, com pontos ganhos, sequências, sacando e recebendo e o gráfico do momento da partida.

## O que precisa no computador

| | |
|---|---|
| Sistema | Windows 10 ou 11, 64 bits |
| Memória | 8 GB ou mais |
| Espaço | ~1 GB (mais ~3 GB se usar o vídeo vertical) |
| Placa de vídeo NVIDIA | opcional: deixa o vídeo vertical muito mais rápido |
| Microsoft Edge WebView2 | já vem no Windows 11 e no 10 atualizado (o instalador avisa se faltar) |

## Dicas

- Filme com o celular parado, de trás da quadra, pegando a quadra inteira.
- Os vídeos gerados ficam em `Gerados/<nome do jogo>/` dentro da pasta dos seus vídeos.
- Para colocar o placar certo quando a gravação começou no meio do jogo: **Marcar pontos → Começo do vídeo**.

## Para desenvolvedores

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt pywebview scikit-learn joblib scipy
.venv\Scripts\python app\app.py
```

- `app/`: o app (pywebview + HTML em `app/web`).
- `scripts/`: geração dos vídeos, placar, estatísticas, YOLO/TrackNet.
- `ia-pontos/`: IA que acha os pontos (`treinar.py`, `detectar.py`).
- `instalador/`: `montar.py` monta o Python embutido e chama o Inno Setup (`instalador.iss`).

### Enviar pro canal (opcional)

O botão **Enviar pro canal** manda os lances marcados para o catálogo de cenas do Creator Studio e copia o vídeo e a marcação para uma pasta do Google Drive. Ele só aparece se o `painel_config.json` tiver:

```json
"_canal": { "url": "https://<projeto>.supabase.co", "chave": "<chave pública>", "projeto": "<id do projeto>", "pasta_drive": "G:\\Meu Drive\\..." }
```

O que já foi enviado fica em `<vídeo>_canal.json`, ao lado da marcação: clicar de novo manda só a diferença (`scripts/enviar_canal.py`).

## Licença

[GNU AGPL-3.0](LICENSE). O instalador inclui programas de terceiros (FFmpeg, Python, OpenCV, TrackNetV3, YOLO…), cada um com a sua licença: veja [AVISOS-DE-TERCEIROS.md](AVISOS-DE-TERCEIROS.md).
