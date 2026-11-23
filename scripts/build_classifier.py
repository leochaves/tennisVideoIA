"""Treina um classificador de golpes com base nos dados corrigidos.

Lê o _training_dataset.csv acumulado pelas correções do shot_reviewer.py
e treina um modelo RandomForest que substitui as regras manuais.

O modelo treinado é salvo como shot_classifier.pkl e usado automaticamente
pelo classify_shots.py quando presente.

Uso:
  python scripts/build_classifier.py videos/

  # Especificar dataset diretamente
  python scripts/build_classifier.py --dataset videos/sample6_training_dataset.csv

  # Ver importância das features
  python scripts/build_classifier.py videos/ --importance

  # Testar apenas (sem salvar)
  python scripts/build_classifier.py videos/ --dry-run
"""
import argparse
import glob
import os
import warnings
warnings.filterwarnings('ignore')

import numpy as np
import pandas as pd


FEATURES = [
    'bvx_before', 'bvy_before',
    'bvx_after',  'bvy_after',
    'active_wrist_x', 'active_wrist_y',
    'shoulder_y', 'overhead',
]
# features derivadas calculadas em load_data()
DERIVED = ['ball_side_right', 'wrist_side_right']
ALL_FEATURES = FEATURES + DERIVED

LABELS = ['forehand', 'backhand', 'serve', 'smash']


def load_data(csv_paths):
    dfs = []
    for p in csv_paths:
        try:
            df = pd.read_csv(p)
            dfs.append(df)
            print(f'  {p}: {len(df)} amostras')
        except Exception as e:
            print(f'  AVISO: não consegui ler {p}: {e}')
    if not dfs:
        return None
    df = pd.concat(dfs, ignore_index=True)
    # filtra labels válidos
    df = df[df['label'].isin(LABELS)].copy()
    # features derivadas
    df['ball_side_right']  = (df['ball_side'] == 'right').astype(int)
    df['wrist_side_right'] = (df['wrist_side'] == 'right').astype(int)
    # substitui -1 (ausente) por 0
    for col in ALL_FEATURES:
        if col in df.columns:
            df[col] = df[col].replace(-1, 0).fillna(0)
    return df


def train(df, model_path, dry_run=False, show_importance=False):
    try:
        from sklearn.ensemble import RandomForestClassifier, GradientBoostingClassifier
        from sklearn.model_selection import cross_val_score, StratifiedKFold
        from sklearn.preprocessing import LabelEncoder
        import joblib
    except ImportError:
        print('ERRO: scikit-learn não instalado. Execute:')
        print('  .venv\\Scripts\\pip install scikit-learn joblib')
        return

    X = df[ALL_FEATURES].values
    y = df['label'].values

    print(f'\nDataset: {len(df)} amostras')
    from collections import Counter
    dist = Counter(y)
    for label in LABELS:
        print(f'  {label}: {dist.get(label, 0)} amostras')

    if len(df) < 20:
        print('\nAVISO: poucas amostras (< 20). Continue coletando correções.')
        print('O classificador só vale a pena com ≥ 50 amostras por classe.')
        if not dry_run and len(df) >= 10:
            print('Treinando mesmo assim (qualidade limitada)...')
        elif dry_run or len(df) < 10:
            return

    # cross-validation
    clf = RandomForestClassifier(n_estimators=200, max_depth=8,
                                  class_weight='balanced', random_state=42)
    cv = StratifiedKFold(n_splits=min(5, len(df) // max(1, len(LABELS))))
    if cv.get_n_splits() >= 2:
        scores = cross_val_score(clf, X, y, cv=cv, scoring='f1_weighted')
        print(f'\nCross-val F1 (weighted): {scores.mean():.3f} ± {scores.std():.3f}')
    else:
        print('\nAVISO: poucas amostras para cross-validation.')

    if dry_run:
        print('\nModo dry-run: modelo não salvo.')
        return

    # treina final com todos os dados
    clf.fit(X, y)
    import joblib
    joblib.dump({'model': clf, 'features': ALL_FEATURES, 'labels': LABELS}, model_path)
    print(f'\nModelo salvo: {model_path}')
    print('Para usar: classify_shots.py lerá automaticamente o modelo se encontrar este arquivo.')

    if show_importance:
        imp = clf.feature_importances_
        print('\nImportância das features:')
        for feat, score in sorted(zip(ALL_FEATURES, imp), key=lambda x: -x[1]):
            bar = '█' * int(score * 40)
            print(f'  {feat:<22s} {score:.3f}  {bar}')


def main():
    p = argparse.ArgumentParser(description='Treina classificador de golpes')
    p.add_argument('folder', nargs='?', default='.',
                   help='Pasta com arquivos _training_dataset.csv (default: .)')
    p.add_argument('--dataset', default=None,
                   help='CSV específico de dataset (ignora folder)')
    p.add_argument('--out', default=None,
                   help='Caminho do modelo .pkl (default: models/shot_classifier.pkl)')
    p.add_argument('--importance', action='store_true',
                   help='Mostrar importância de cada feature')
    p.add_argument('--dry-run', action='store_true',
                   help='Avaliar sem salvar o modelo')
    args = p.parse_args()

    # localiza CSVs
    if args.dataset:
        csv_files = [args.dataset]
    else:
        pattern = os.path.join(args.folder, '**', '*_training_dataset.csv')
        csv_files = glob.glob(pattern, recursive=True)
        if not csv_files:
            pattern2 = os.path.join(args.folder, '*_training_dataset.csv')
            csv_files = glob.glob(pattern2)

    if not csv_files:
        print(f'Nenhum _training_dataset.csv encontrado em {args.folder}')
        print('Rode o shot_reviewer.py e aplique --corrections no classify_shots.py primeiro.')
        return

    print(f'Datasets encontrados: {len(csv_files)}')
    df = load_data(csv_files)
    if df is None or len(df) == 0:
        print('Nenhuma amostra válida.')
        return

    # modelo destino
    if args.out:
        model_path = args.out
    else:
        model_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'models')
        os.makedirs(model_dir, exist_ok=True)
        model_path = os.path.join(model_dir, 'shot_classifier.pkl')

    train(df, model_path, dry_run=args.dry_run, show_importance=args.importance)


if __name__ == '__main__':
    main()
