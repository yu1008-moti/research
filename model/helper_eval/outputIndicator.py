import pandas as pd
import matplotlib.pyplot as plt
from scipy import stats
from string import Template
import duckdb as db
import argparse


# 文字サイズは「タイトル > サブタイトル > 軸ラベル > 目盛・凡例」の段差を小さめに揃える
# （タイトルだけ大きく、目盛はデフォルト 10pt のまま…という不揃いを防ぐ）
TITLE_FONTSIZE = 22     # fig.suptitle
SUBTITLE_FONTSIZE = 18  # 各パネルのタイトル
LABEL_FONTSIZE = 22     # 軸ラベル（Time ID / Metric Value / 全体の Model など）
XTICK_FONTSIZE = 20     # 各パネルの x 軸目盛ラベル（HGT+GRU / 3600 など）
YTICK_FONTSIZE = 18     # 各パネルの y 軸目盛ラベル（0.2 など）
OTHER_FONTSIZE = 13     # 凡例など
SIG_FONTSIZE = 26      # 有意差記号（*）: アスタリスクはグリフが小さいので他より大きめ
LW = 1.5                # 有意差ブラケットの線幅

plt.rcParams.update({
    'font.size': OTHER_FONTSIZE,
    'axes.titlesize': SUBTITLE_FONTSIZE,
    'axes.labelsize': LABEL_FONTSIZE,
    'xtick.labelsize': XTICK_FONTSIZE,
    'ytick.labelsize': YTICK_FONTSIZE,
    'xtick.major.pad': 8,  # 左下の角で y 目盛 "0.0" と x 目盛 "3600" が重ならないよう x 目盛を少し下げる
    'legend.fontsize': OTHER_FONTSIZE,
    'legend.title_fontsize': OTHER_FONTSIZE,
    'figure.titlesize': TITLE_FONTSIZE,
    'figure.labelsize': LABEL_FONTSIZE,  # fig.supxlabel
})


MODEL_COLOR = {'HGT+GRU': '#0072B2', 'HGT': '#009E73', 'GRU': '#E69F00'}
MOSAIC = [
    ['ACC', 'PRE(POS)', 'REC(POS)', 'F1(POS)'],
    ['ACC', 'PRE(NEG)', 'REC(NEG)', 'F1(NEG)'],
]
STRATEGY_TITLE = {'L': 'Long', 'S': 'Short', 'LS': 'Long-Short'}
LABEL_LIST = ['TOPIX', 'HGT+GRU(L)', 'HGT+GRU(S)', 'HGT+GRU(LS)', 'HGT(L)', 'HGT(S)', 'HGT(LS)', 'GRU(L)', 'GRU(S)', 'GRU(LS)']
METRICS = {
    'ACC': 'Accuracy',
    'PRE(POS)': 'Precision (POS)', 'PRE(NEG)': 'Precision (NEG)',
    'REC(POS)': 'Recall (POS)', 'REC(NEG)': 'Recall (NEG)',
    'F1(POS)': 'F1 score (POS)', 'F1(NEG)': 'F1 score (NEG)'
}

IMAGES_DIR = 'eval_data/images'
RETURN_SUMMARY_DIR = 'csv'


def add_sig_bracket(
    ax, x1, x2, y, h, text="*", text_offset=0.02, lw=LW, fontsize=SIG_FONTSIZE
):
    """
    ax: Matplotlib Axes
    x1, x2: 比較する2群のX座標
    y: ブラケットの底辺となるY座標（棒やエラーバーの上端より少し上）
    h: ブラケットの縦線の高さ
    text: 表示する文字列（"*", "**", "n.s.", "p < 0.01" など）
    """
    # コ字型のブラケットを描画（同じ段で隣り合うブラケットがくっつかないよう、両端を少し内側に寄せる）
    inset = 0.06
    ax.plot([x1+inset, x1+inset, x2-inset, x2-inset], [y, y + h, y + h, y], lw=lw, c="k")
    # 中央上部にテキストを配置
    # va="bottom" だと文字の下側の余白（ディセンダ分）で「*」が浮いて見えるので、ベースライン基準で線に近づける
    ax.text(
        (x1 + x2) / 2,
        y + h,
        text,
        ha="center",
        va="baseline",
        fontsize=fontsize,
        color="k",
    )
    

def get_product_return(return_summary: pd.DataFrame):
    
    matrix_labels = [l for l in return_summary.columns.tolist() if l.endswith('(POS)') or l.endswith('(NEG)') or l.endswith('ACC')]
    # print(matrix_labels)

    x = pd.concat([pd.DataFrame.from_dict({'tID': [3587]}), return_summary['tID']])
    y = pd.concat(
        [
            pd.DataFrame.from_dict({c:[1] for c in return_summary.columns[1:]}), 
            (return_summary.iloc[:, 1:] + 1)
        ]
    ).reset_index(drop=True)
    
    prod_y = y.loc[:, LABEL_LIST].copy()
    # prod_y.loc[:, ['TOPIX', 'HGT+GRU(L)', 'HGT+GRU(LS)', 'HGT(L)', 'HGT(LS)', 'GRU(L)', 'GRU(LS)']] = prod_y.loc[:, ['TOPIX', 'HGT+GRU(L)', 'HGT+GRU(LS)', 'HGT(L)', 'HGT(LS)', 'GRU(L)', 'GRU(LS)']].cumprod()
    prod_y.loc[ :, LABEL_LIST[0]   ] = prod_y.loc[ :, LABEL_LIST[0]   ].cumprod()
    prod_y.loc[ :, LABEL_LIST[1::3]] = prod_y.loc[ :, LABEL_LIST[1::3]].cumprod()
    prod_y.loc[ :, LABEL_LIST[2::3]] = prod_y.loc[ :, LABEL_LIST[2::3]].cumprod()
    prod_y.loc[ :, LABEL_LIST[3::3]] = prod_y.loc[ :, LABEL_LIST[3::3]].cumprod()
    
    return x, prod_y


def get_culmative_return(x, prod_y, k):
    # 戦略(L / S / LS)ごとにパネルを分け、各パネルで TOPIX と 3 モデルを比較する
    # 色 = モデル（全パネル共通）、凡例に最終値を併記
    xs = x['tID'].to_numpy()

    fig, axes = plt.subplots(1, 3, figsize=(16, 6), sharey=True, constrained_layout=True)
    for ax, s in zip(axes, STRATEGY_TITLE):
        ax.axhline(1.0, color='#999999', lw=0.8, zorder=0)  # 元本ライン
        ax.plot(xs, prod_y['TOPIX'], color='#333333', lw=1.6,
                label=f"TOPIX  ({prod_y['TOPIX'].iloc[-1]:.4f})", zorder=2)
        for m, c in MODEL_COLOR.items():
            col = f'{m}({s})'
            ax.plot(xs, prod_y[col], color=c, lw=1.6,
                    label=f'{m}  ({prod_y[col].iloc[-1]:.4f})', zorder=3)
        ax.set_title(STRATEGY_TITLE[s], fontsize=SUBTITLE_FONTSIZE)
        ax.set_xlabel('Time ID')
        ax.set_xlim(xs[0], xs[-1])
        ax.grid()
        for sp in ('top', 'right'):
            ax.spines[sp].set_visible(False)
        # 凡例はグラフの下に出して線と重ならないようにする
        ax.legend(loc='upper center', bbox_to_anchor=(0.5, -0.18), ncol=2, frameon=False,
                  title='final value', alignment='center', columnspacing=1.2, handlelength=1.5)
    axes[0].set_ylabel('Cumulative Return')
    fig.suptitle(f'Cumulative Product of Returns by Strategy (k={k})', fontsize=TITLE_FONTSIZE)
    plt.savefig(f'{IMAGES_DIR}/cum_return_by_strategy.png', dpi=300, bbox_inches='tight')
    plt.close()


def get_metrics_by_classification_indicator(mosaic, model_color, metrics, return_summary: pd.DataFrame, window_size=20):
    # 分類指標を指標ごとのパネルに分け、3 モデルを比較する
    # レイアウト: 左列 = Accuracy（2 行ぶち抜き）、上段 = POS、下段 = NEG
    # 細線 = 各期の生の値、太線 = 移動平均、凡例 = 全期間平均

    ind = return_summary.iloc[:, 1:].copy()   # y は +1 と先頭行の 1 が入っているので元の return_summary を使う
    t = return_summary['tID'].to_numpy()

    fig, axd = plt.subplot_mosaic(mosaic, figsize=(18, 8), sharex=True, constrained_layout=True)
    for key, name in metrics.items():
        ax = axd[key]
        for m, c in model_color.items():
            s = ind[f'{m}_{key}']
            ax.plot(t, s, color=c, lw=0.6, alpha=0.25)  # 生の値（薄く）
            ax.plot(t, s.rolling(window_size).mean(), color=c, lw=1.8, label=f'{m}')# label=f'{m}  (mean {s.mean():.3f})')  # 移動平均
        # 外れ値で軸が伸びないよう、生データの 1〜99% 点で表示範囲を決める
        vals = ind[[f'{m}_{key}' for m in model_color]].stack()
        lo, hi = vals.quantile(0.01), vals.quantile(0.99)
        pad = (hi - lo) * 0.08
        ax.set_ylim(0, 1)  # 下側は凡例のぶん広めに
        ax.axhline(0.5, color='#999999', lw=0.8, ls='--', zorder=0)  # 0.5 参照線
        ax.set_title(name, fontsize=SUBTITLE_FONTSIZE)
        ax.grid(color='#e5e5e5', lw=0.6)
        for sp in ('top', 'right'):
            ax.spines[sp].set_visible(False)
        # パネルが細いので凡例は 1 列（3 列だと幅がはみ出して constrained_layout が崩れる）
        if key == 'ACC':
            ax.legend(loc='lower left', frameon=False, ncol=1)
    for key in mosaic[-1]:  # 最下段のパネルにだけ x ラベル
        axd[key].set_xlabel('Time ID')
    axd['ACC'].set_ylabel('Metric Value')
    axd['ACC'].set_xlim(t[0], t[-1])  # sharex なので全パネルに反映
    fig.suptitle(f'Classification Metrics by Model (thin: raw, bold: {window_size}-period moving average)', fontsize=TITLE_FONTSIZE)
    plt.savefig(f'{IMAGES_DIR}/metrics_by_indicator.png', dpi=300, bbox_inches='tight')
    plt.close()



def get_wilcoxon_images(mosaic, model_color, metrics, return_summary):
    
    # 列順はモデル優先: 指標 k・モデル n → 列 k + n * len(metrics)（metrics / model_color は metrics_by_indicator のセルで定義）
    matrix_cols = [f'{m}_{key}' for m in model_color for key in metrics]
    
    matrix = return_summary.loc[:, matrix_cols].reset_index(drop=True)  # y は +1 済みなので元の return_summary を使う
    
    bracket_tuple = []
    for i, col1 in enumerate(matrix_cols):
        for j, col2 in enumerate(matrix_cols[i+1:], start=i+1):
            if col1 != col2:
                stat, p = stats.wilcoxon(matrix.iloc[:, i], matrix.iloc[:, j])
                sig_symbol = ''
                if   p < 0.001:
                    sig_symbol = '***'
                elif p < 0.01:
                    sig_symbol = '**'
                elif p < 0.05:
                    sig_symbol = '*'
                # print(f"[{col1:<11}] - [{col2:<11}] : stat={stat}, p={p}, {sig_symbol}")
                if sig_symbol != '':
                    bracket_tuple.append((i, j, sig_symbol))
    # print(bracket_tuple)
    
    # Evaluation Indicator wilcoxon test (HGT+GRU vs HGT vs GRU)
    # 体裁・配置は metrics_by_indicator.png に合わせる（左列 = Accuracy、上段 = POS、下段 = NEG）
    n_metrics = len(metrics)  # matrix の列順: 指標 k → 列 [k, k + n_metrics, k + 2 * n_metrics]

    fig, axd = plt.subplot_mosaic(mosaic, figsize=(18, 8), constrained_layout=True)  # ACC が 2 行ぶち抜きなので sharey せず各パネルで ylim を揃える
    for k, (key, name) in enumerate(metrics.items()):
        ax = axd[key]
        cols = [k + n * n_metrics for n in range(len(model_color))]
        bp = ax.boxplot(
            matrix.iloc[:, cols], patch_artist=True, widths=0.75,  # 箱を太くして目立たせる（箱同士の間隔は狭くなる）
            boxprops=dict(lw=2.0),
            whiskerprops=dict(lw=2.0),
            capprops=dict(lw=2.0),
            medianprops=dict(color='#222222', lw=2.4),
        )
        for patch, flier, c in zip(bp['boxes'], bp['fliers'], model_color.values()):
            patch.set_facecolor(c)
            flier.set(marker='o', markersize=5, markerfacecolor=c, markeredgecolor=c, alpha=0.6)

        ax.set_title(name, fontsize=SUBTITLE_FONTSIZE)
        ax.set_ylim(0.0, 1.32)  # 上部はブラケット用の余白（2 段ぶん）
        ax.set_yticks([0.0, 0.2, 0.4, 0.6, 0.8, 1.0])  # 余白部分に目盛を出さない
        ax.set_xticks(range(1, len(model_color) + 1), list(model_color))
        ax.grid(axis='y')
        ax.set_axisbelow(True)
        for sp in ('top', 'right'):
            ax.spines[sp].set_visible(False)

        # 有意差ブラケット（同じ指標内のモデル間のみ描く）
        if name == 'Accuracy': h = 0.012  # ブラケットの縦線の高さ
        else : h = 0.012  # ブラケットの縦線の高さ
        # 最下段ブラケットの底辺: 全パネルで高さを揃える。
        # 全データの最大値（外れ値含む; 現状は Recall (POS) の HGT）のすぐ上 = どのパネルでも箱ひげと重ならない高さ
        y0 = matrix.max().max() + 0.05
        dy = 0.08 if name == 'Accuracy' else 0.15  # 段の間隔（半分の高さのパネルは記号が相対的に大きいので広め）
        # 短いブラケットから順に、横方向に重ならない一番低い段へ置く
        # （隣同士の比較は同じ段に並び、両端の比較はその上の段に来る）
        pairs = sorted(
            [(cols.index(i) + 1, cols.index(j) + 1, s) for i, j, s in bracket_tuple if i in cols and j in cols],
            key=lambda p: p[1] - p[0],
        )
        levels = []  # 各段に置いたブラケットの (x1, x2)
        for x1, x2, sig_symbol in pairs:
            lv = next((n for n, used in enumerate(levels) if all(x2 <= a or x1 >= b for a, b in used)), len(levels))
            if lv == len(levels):
                levels.append([])
            levels[lv].append((x1, x2))
            add_sig_bracket(ax, x1, x2, y0 + lv * dy, h, text=sig_symbol)

    axd['ACC'].set_ylabel('Metric Value')
    fig.supxlabel('Model')
    fig.suptitle('Wilcoxon signed-rank test for classification metrics', fontsize=TITLE_FONTSIZE)
    plt.savefig(f'{IMAGES_DIR}/metrics_boxplot.png', dpi=300, bbox_inches='tight')
    plt.close()
    

def set_return_summary(gru_hgt_id:str, hgt_id:str, gru_id:str, return_summary_path) -> None:
    sql_string = None
    with open(f'./model/helper_eval/output_return_summary.sql', 'r') as f:
        sql_string = f.read()
    assert sql_string is not None, "Failed to read SQL file."
    sql = Template(sql_string).substitute(
        gru_hgt_id=gru_hgt_id,
        hgt_id=hgt_id,
        gru_id=gru_id,
        return_summary_path=return_summary_path
    )
    conn = db.connect(database=':memory:')
    db.execute(sql)
    conn.close()
    return


def main(gru_hgt_id:str, hgt_id:str, gru_id:str, return_summary_path:str, k:int):
    set_return_summary(gru_hgt_id, hgt_id, gru_id, return_summary_path)
    return_summary = pd.read_csv(return_summary_path)
    x, prod_y = get_product_return(return_summary)
    get_culmative_return(x, prod_y, k)
    get_metrics_by_classification_indicator(MOSAIC, MODEL_COLOR, METRICS, return_summary)
    get_wilcoxon_images(MOSAIC, MODEL_COLOR, METRICS, return_summary)


if __name__ == '__main__':
    argparser = argparse.ArgumentParser(description="Generate evaluation indicators and plots.")
    argparser.add_argument('--k'                    , default=20                       , type=int, required=True, help="Model ID for HGT+GRU evaluation results.")
    argparser.add_argument('--gru-hgt-id'           , default="20261127_024449"        , type=str, required=True, help="Model ID for HGT+GRU evaluation results.")
    argparser.add_argument('--hgt-id'               , default="20261128_115026"        , type=str, required=True, help="Model ID for HGT     evaluation results.")
    argparser.add_argument('--gru-id'               , default="20261128_001009"        , type=str, required=True, help="Model ID for     GRU evaluation results.")
    argparser.add_argument('--return-summary-path'  , default="csv/return_summary.csv" , type=str, required=True, help="Path to save the return summary CSV file.")
    args = argparser.parse_args()
    main(
        gru_hgt_id=args.gru_hgt_id,
        hgt_id=args.hgt_id,
        gru_id=args.gru_id,
        return_summary_path=args.return_summary_path,
        k=args.k
    )