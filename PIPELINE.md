# Pipeline — Tennis Video IA

## Scripts relevantes (os outros são rascunhos/experimentos)

| Script | Função |
|---|---|
| `roi_selector.py` | Seleciona polígono ROI clicando no vídeo |
| `yolo_detect.py` | Detecta bola + jogadores com YOLOv8x |
| `filter_stationary_ball.py` | Remove bolas estacionárias (artefatos YOLO) |
| `pose_detect.py` | Detecta keypoints do jogador com YOLOv8x-pose |
| `classify_shots.py` | Classifica golpes (forehand/backhand/serve/smash) |
| `point_segments.py` | Agrupa golpes em pontos (start/end de cada rally) |
| `cut_by_segments.py` | Corta o vídeo pelos segmentos gerados |
| `annotate_video.py` | Gera vídeo anotado com bola + esqueleto + golpes |
| `calibrate_ball_hsv.py` | Calibra cor HSV da bola para um vídeo específico |

---

## Pipeline completo — passo a passo

### Variáveis que você vai substituir

```
VIDEO=videos/MEU_VIDEO.mp4
PREFIX=videos/MEU_VIDEO          # sem extensão
POLY=1889,294,1290,302,...       # obtido com roi_selector.py
```

---

### 0. (Opcional) Selecionar ROI com polígono

Clique nos vértices da área de jogo. Pressione **ENTER** para confirmar.
Copie o valor `--poly` exibido no terminal.

```powershell
.venv\Scripts\python.exe scripts/roi_selector.py $VIDEO
```

---

### 1. Detectar bola e jogadores com YOLO

```powershell
.venv\Scripts\python.exe scripts/yolo_detect.py $VIDEO `
    --model yolov8x.pt `
    --imgsz 1280 `
    --conf 0.15 `
    --classes 0 32 38 `
    --poly $POLY `
    --out ${PREFIX}_yolo.csv
```

> Saída: `${PREFIX}_yolo.csv` e `${PREFIX}_yolo.mp4` (preview anotado)  
> Classes: 0=person, 32=sports ball, 38=tennis racket

---

### 2. Remover bola estacionária (falsos positivos)

```powershell
.venv\Scripts\python.exe scripts/filter_stationary_ball.py `
    ${PREFIX}_yolo.csv `
    --out ${PREFIX}_yolo_filtered.csv
```

> Saída: `${PREFIX}_yolo_filtered.csv`

---

### 3. Detectar pose do jogador

```powershell
.venv\Scripts\python.exe scripts/pose_detect.py $VIDEO `
    --skip 2 `
    --device cuda `
    --poly $POLY `
    --out ${PREFIX}_pose.csv
```

> Saída: `${PREFIX}_pose.csv` e `${PREFIX}_pose.mp4`  
> `--skip 2` = processa 1 em cada 2 frames (mais rápido, suficiente)

---

### 4. Classificar golpes

```powershell
.venv\Scripts\python.exe scripts/classify_shots.py `
    ${PREFIX}_yolo_filtered.csv `
    ${PREFIX}_pose.csv `
    --out ${PREFIX}_shots.json
```

> Saída: `${PREFIX}_shots.json`  
> Cada entrada: `frame, time, shot_type, confidence, player_id, ball_x, ball_y`

---

### 5. Agrupar golpes em pontos

```powershell
.venv\Scripts\python.exe scripts/point_segments.py `
    ${PREFIX}_shots.json `
    --video $VIDEO `
    --point-gap 5.0 `
    --pre 2.0 `
    --post 2.0 `
    --out ${PREFIX}_points.json
```

> Saída: `${PREFIX}_points.json`  
> `--point-gap` = segundos de silêncio entre golpes para separar pontos  
> `--pre / --post` = margem antes/depois de cada ponto

---

### 6. Cortar o vídeo pelos pontos

```powershell
.venv\Scripts\python.exe scripts/cut_by_segments.py $VIDEO `
    ${PREFIX}_points.json `
    --filter-label point `
    --out ${PREFIX}_play.mp4
```

> Saída: `${PREFIX}_play.mp4` — vídeo com apenas os pontos

---

### 7. (Opcional) Gerar vídeo anotado para revisão

```powershell
.venv\Scripts\python.exe scripts/annotate_video.py $VIDEO `
    --ball   ${PREFIX}_yolo_filtered.csv `
    --pose   ${PREFIX}_pose.csv `
    --shots  ${PREFIX}_shots.json `
    --points ${PREFIX}_points.json `
    --out    ${PREFIX}_annotated.mp4
```

> Saída: `${PREFIX}_annotated.mp4`  
> Mostra: bola (amarelo) + rastro + esqueleto verde + nome do golpe + barra de progresso do ponto

---

## Exemplo com sample2

```powershell
$POLY = "1889,294,1290,302,839,278,36,193,42,716,39,959,1904,969"

.venv\Scripts\python.exe scripts/yolo_detect.py videos/sample2.mp4 `
    --model yolov8x.pt --imgsz 1280 --conf 0.15 --classes 0 32 38 `
    --poly $POLY --out videos/sample2_yolo.csv

.venv\Scripts\python.exe scripts/filter_stationary_ball.py `
    videos/sample2_yolo.csv --out videos/sample2_yolo_filtered.csv

.venv\Scripts\python.exe scripts/pose_detect.py videos/sample2.mp4 `
    --skip 2 --device cuda --poly $POLY --out videos/sample2_pose.csv

.venv\Scripts\python.exe scripts/classify_shots.py `
    videos/sample2_yolo_filtered.csv videos/sample2_pose.csv `
    --out videos/sample2_shots.json

.venv\Scripts\python.exe scripts/point_segments.py `
    videos/sample2_shots.json --video videos/sample2.mp4 `
    --out videos/sample2_points.json

.venv\Scripts\python.exe scripts/cut_by_segments.py videos/sample2.mp4 `
    videos/sample2_points.json --filter-label point `
    --out videos/sample2_play.mp4

.venv\Scripts\python.exe scripts/annotate_video.py videos/sample2.mp4 `
    --ball videos/sample2_yolo_filtered.csv `
    --pose videos/sample2_pose.csv `
    --shots videos/sample2_shots.json `
    --points videos/sample2_points.json `
    --out videos/sample2_annotated.mp4
```

---

## Parâmetros para ajustar (quando a detecção não está boa)

| Parâmetro | Script | Padrão | Quando aumentar |
|---|---|---|---|
| `--conf` | `yolo_detect.py` | 0.15 | Muitos falsos positivos |
| `--imgsz` | `yolo_detect.py` | 1280 | Bola pequena / longe |
| `--max-move` | `filter_stationary_ball.py` | 8px | Remove bola real junto |
| `--gap-reappear` | `classify_shots.py` | 40 frames | Muitos falsos golpes |
| `--point-gap` | `point_segments.py` | 5.0s | Pontos partindo ao meio |
| `--pre` / `--post` | `point_segments.py` | 2.0s | Cortando o início/fim |
| `--min-shots` | `point_segments.py` | 1 | Segmentos com 1 detecção espúria |

---

## Arquivos gerados por vídeo

```
MEU_VIDEO_yolo.csv            ← detecções brutas YOLO
MEU_VIDEO_yolo.mp4            ← preview YOLO (opcional)
MEU_VIDEO_yolo_filtered.csv   ← bola sem estacionárias
MEU_VIDEO_pose.csv            ← keypoints dos jogadores
MEU_VIDEO_pose.mp4            ← preview pose (opcional)
MEU_VIDEO_shots.json          ← golpes classificados
MEU_VIDEO_points.json         ← intervalos de cada ponto
MEU_VIDEO_play.mp4            ← ✅ resultado final cortado
MEU_VIDEO_annotated.mp4       ← vídeo de revisão com anotações
```
