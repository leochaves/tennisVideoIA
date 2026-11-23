# Tennis Video Shortener

Projeto Python para reduzir vídeos de partidas de tênis removendo trechos onde a bola/ação está parada.

Visão geral do método
- Usa OpenCV para estimar movimento por diferença entre frames.
- Agrega um sinal de movimento e detecta segmentos estáticos com duração mínima.
- Usa MoviePy para recortar e concatenar os trechos restantes.

Instalação

```bash
pip install -r requirements.txt
```

Uso básico

```bash
python -m src.shorten input.mp4 output.mp4 --min-static 1.5 --motion-threshold 5000
```

Parâmetros principais
- `--min-static`: duração mínima (segundos) de um trecho estático a ser removido.
- `--motion-threshold`: limiar de movimento (valor agregado) abaixo do qual consideramos "parado". Ajustar conforme a câmera e resolução.

Próximos passos
- Testar com vídeos reais e ajustar `--motion-threshold` e smoothing.
- Melhorar detecção para ignorar pequenas oscilações da câmera ou presença de espectadores.
