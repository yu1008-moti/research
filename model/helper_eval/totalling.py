import os
import pandas as pd
import torch
import matplotlib.pyplot as plt
import duckdb as db
from typing import Optional, Tuple
import scripts.datap.graph.const as c
from scripts.datap.graph.dataset import MarketDataset
from model.helper import GREEN, MAGENTA, CYAN, END


class Evaluation:
    """評価期間 (eval_split) に対するモデル評価.

    - 分類指標: CrossEntropy loss / accuracy / precision・recall・f1-score (クラス別, macro, weighted)
    - 売買シミュレーション: 各日 P(pos)-P(neg) の上位 top_k 銘柄を等ウェイトでロング,
      下位 top_k 銘柄をショートした日次リターン, およびリスクフリーレートを用いた Sharpe ratio

    前提: データセット index = tID - c._BASE, 返り値 NxRi は日次の小数リターン.
          tool.risk_free.r_f (年率 %) は _get_risk_free_rate() で日次の小数リターンに換算して使う.
    """

    CLASS_NAMES = tuple(c.CLASS_LABELS)  # labels: [neg, pos] (2値) / [neg, neu, pos] (3値)
    CLASS_POS = CLASS_NAMES.index('pos')
    CLASS_NEG = CLASS_NAMES.index('neg')

    def __init__(self, model: torch.nn.Module, dataset: MarketDataset, criterion: torch.nn.Module,
                 eval_split: Tuple[int, int], save_eval_dir: str, top_k: int = 20):
        if isinstance(eval_split[0], (tuple, list)):
            eval_split = eval_split
        self.save_eval_dir = save_eval_dir
        self.model = model
        self.dataset = dataset
        self.criterion = criterion
        self.eval_split = (int(eval_split[0]), int(eval_split[1]))
        self.k = top_k
        self.result: dict[str, float] = {}
        self.daily: Optional[pd.DataFrame] = None
        self.confusion: Optional[torch.Tensor] = None  # [真値, 予測] の件数行列


    def _get_risk_free_rate(self) -> pd.DataFrame:
        conn = db.connect(database=":memory:", read_only=False)
        conn.execute(f"attach '{c.ACT_DB_PATH}' as act;")
        conn.execute(f"attach '{c.DEV_DB_PATH}' as dev;")
        df = conn.execute("SELECT * from dev.tool.risk_free;").df()[['tID', 'r_f']]
        conn.close()
        # tool.risk_free.r_f は年率 % (例: 0.5 = 年0.5%) -> 日次の小数リターンへ変換 (252営業日で複利換算)
        df['r_f'] = (1 + df['r_f'] / 100) ** (1 / 252) - 1
        return df
    
    
    def scoring(self, output: torch.Tensor) -> torch.Tensor:
        """1日分のデータに対してモデル推論し, 損失と正解数を返す."""
        # スコア = P(pos) - P(neg) の順位で long / short
        prob  = torch.softmax(output, dim=1)
        score = prob[:, self.CLASS_POS] - prob[:, self.CLASS_NEG]
        return score
    
    
    def get_general_indicators(self, output: torch.Tensor, labels: torch.Tensor) -> dict[str, float]:
        loss       = float(self.criterion(output, labels).item())
        pred       = output.argmax(dim=1)
        correct    = (pred == labels).sum().item()
        accuracy   = correct / labels.size(0) if labels.size(0) > 0 else 0.0
        return {'loss': loss, 'correct': correct, 'accuracy': accuracy}
    
    
    def get_cls_indicators(self, output: torch.Tensor, labels: torch.Tensor, n_cls: int) -> dict[str, float]:
        pred      = output.argmax(dim=1)
        prec_pos  = torch.where(pred   == self.CLASS_POS, (pred == labels).float(), torch.tensor(float('nan'), device=c.DEVICE)).nanmean().item()
        reca_pos  = torch.where(labels == self.CLASS_POS, (pred == labels).float(), torch.tensor(float('nan'), device=c.DEVICE)).nanmean().item()
        f1_pos    = 2 * prec_pos * reca_pos / (prec_pos + reca_pos) if (prec_pos + reca_pos) > 0 else 0.0
        prec_neg  = torch.where(pred   == self.CLASS_NEG, (pred == labels).float(), torch.tensor(float('nan'), device=c.DEVICE)).nanmean().item()
        reca_neg  = torch.where(labels == self.CLASS_NEG, (pred == labels).float(), torch.tensor(float('nan'), device=c.DEVICE)).nanmean().item()
        f1_neg    = 2 * prec_neg * reca_neg / (prec_neg + reca_neg) if (prec_neg + reca_neg) > 0 else 0.0
        confusion = torch.bincount((labels * n_cls + pred).cpu(), minlength=n_cls * n_cls)
        return {
            'precision_pos': prec_pos, 'recall_pos': reca_pos, 'f1_pos': f1_pos,
            'precision_neg': prec_neg, 'recall_neg': reca_neg, 'f1_neg': f1_neg,
            'confusion': confusion
        }
        
    
    def get_ret_indicators(self, returns: torch.Tensor, all_r_f: pd.DataFrame, order: torch.Tensor, tID: int) -> dict[str, float]:
        r_long  = returns[order[:self.k]].mean().item()
        r_short = - returns[order[-self.k:]].mean().item()
        r_long_short = (returns[order[:self.k//2]].mean().item()) + ( - returns[order[-self.k//2:]].mean().item())
        
        r_long_topix = returns[order[:]].mean().item()
        r_short_topix = - returns[order[:]].mean().item()
        r_f = float(all_r_f.set_index('tID')['r_f'].get(tID, 0.0))
        
        l_stocks = order[:self.k].cpu().numpy().tolist()
        s_stocks = order[-self.k:].cpu().numpy().tolist()
        ls_stocks = order[:self.k//2].cpu().numpy().tolist() + order[-self.k//2:].cpu().numpy().tolist()
        return {
            'l_stocks': l_stocks, 's_stocks': s_stocks, 'ls_stocks': ls_stocks,
            'r_long': r_long, 'r_short': r_short, 'r_long_short': r_long_short, 
            'r_long_topix': r_long_topix, 'r_short_topix': r_short_topix, 'r_f': r_f
        }


    def simulate(self) -> pd.DataFrame:
        """評価期間を1日ずつ推論し, 日次の損失・正解数・ポートフォリオリターンを返す."""
        rows = []
        n_cls = len(self.CLASS_NAMES)
        confusion = torch.zeros(n_cls * n_cls, dtype=torch.long)
        all_r_f = self._get_risk_free_rate()
        
        self.model.eval()
        with torch.no_grad():
            for idx in range(self.eval_split[0], self.eval_split[1] + 1):
                tID = idx + c._BASE
                data = self.dataset.get(idx)
                if data["stock"].labels.size(0) == 0:  # 予測対象 0 件の日は loss が NaN になるためスキップ
                    continue
                
                labels  = torch.argmax(data["stock"].labels.long(), dim=1).to(c.DEVICE)
                returns = data["stock"].returns.reshape(-1).to(c.DEVICE)
                output  = self.model(data)

                order = torch.argsort(self.scoring(output), descending=True)
                
                ind_cls = self.get_cls_indicators(output, labels, n_cls)
                ind_gen = self.get_general_indicators(output, labels)
                ind_ret = self.get_ret_indicators(returns, all_r_f, order, tID)

                rows.append({
                    'tID'           : tID, 
                    'loss'          : ind_gen['loss'],
                    'correct'       : ind_gen['correct'],
                    'accuracy'      : ind_gen['accuracy'],
                    'precision_pos' : ind_cls['precision_pos'],
                    'recall_pos'    : ind_cls['recall_pos'],
                    'f1_pos'        : ind_cls['f1_pos'],
                    'precision_neg' : ind_cls['precision_neg'],
                    'recall_neg'    : ind_cls['recall_neg'],
                    'f1_neg'        : ind_cls['f1_neg'],
                    'n'             : labels.size(0),
                    'l_stocks'      : ind_ret['l_stocks'],
                    's_stocks'      : ind_ret['s_stocks'],
                    'ls_stocks'     : ind_ret['ls_stocks'],
                    'r_long'        : ind_ret['r_long'],
                    'r_short'       : ind_ret['r_short'],
                    'r_long_short'  : ind_ret['r_long_short'],
                    'r_long_topix'  : ind_ret['r_long_topix'],
                    'r_short_topix' : ind_ret['r_short_topix'],
                    'r_f'           : ind_ret['r_f']
                })
                
                confusion += ind_cls['confusion']

        self.confusion = confusion.reshape(n_cls, n_cls)
        self.daily = pd.DataFrame(rows)
        return self.daily


    @staticmethod
    def _sharpe(excess: pd.Series, periods: int = 252) -> float:
        sd = excess.std()
        return float(excess.mean() / sd * (periods ** 0.5)) if sd and sd > 0 else 0.0


    def evaluate(self) -> dict[str, float]:
        """simulate() を実行して集計し, 結果を表示して dict で返す."""
        df = self.simulate() if self.daily is None else self.daily
        n_total = int(df['n'].sum())
        self.result = { # baseline-sharpe-ratio : 0.5175093301598428
            'n_total'           : n_total,
            'loss'              : float((df['loss']          * df['n']).sum() / n_total),
            'accuracy'          : float((df['accuracy']      * df['n']).sum() / n_total),
            
            'precision_pos'     : float((df['precision_pos'] * df['n']).sum() / n_total),
            'recall_pos'        : float((df['recall_pos']    * df['n']).sum() / n_total),
            'f1_pos'            : float((df['f1_pos']        * df['n']).sum() / n_total),
            
            'precision_neg'     : float((df['precision_neg'] * df['n']).sum() / n_total),
            'recall_neg'        : float((df['recall_neg']    * df['n']).sum() / n_total),
            'f1_neg'            : float((df['f1_neg']        * df['n']).sum() / n_total),
            
            'r_long'            : float((1 +       df['r_long']).cumprod().iloc[-1].item() - 1),
            'r_short'           : float((1 +      df['r_short']).cumprod().iloc[-1].item() - 1),
            'r_long_short'      : float((1 + df['r_long_short']).cumprod().iloc[-1].item() - 1),
            'r_long_topix'      : float((1 + df['r_long_topix']).cumprod().iloc[-1].item() - 1),
            'r_short_topix'     : float((1 + df['r_short_topix']).cumprod().iloc[-1].item() - 1),
            
            'sharpe_long'       : self._sharpe(df['r_long']        - df['r_f']),
            'sharpe_short'      : self._sharpe(df['r_short']       - df['r_f']),
            'sharpe_long_short' : self._sharpe(df['r_long_short']  - df['r_f']),
            'sharpe_long_topix' : self._sharpe(df['r_long_topix']  - df['r_f']),
            'sharpe_short_topix': self._sharpe(df['r_short_topix'] - df['r_f']),
        }
        report = self.classification_report()
        for avg in ('macro', 'weighted'):
            for m in ('precision', 'recall', 'f1'):
                self.result[f'{avg}_{m}'] = float(report.loc[f'{avg} avg', m])

        print(f"{CYAN}[Evaluation] tID idx {self.eval_split[0]}-{self.eval_split[1]} ({len(df)} days), top_k={self.k}{END}")
        for k, v in self.result.items():
            print(f"  {k:15s}: {v:.4f}")
        self.print_classification_report(report)
        self.plot_confusion_matrix()
        return self.result


    def classification_report(self) -> pd.DataFrame:
        """混同行列からクラス別 / macro / weighted の precision・recall・f1-score を算出する.

        分母が 0 のクラス (予測 0 件 or 真値 0 件) の指標は 0 とする (sklearn の zero_division=0 と同じ).
        """
        assert self.confusion is not None, "Call simulate() first."
        cm = self.confusion.double()
        tp = cm.diag()
        pred_cnt = cm.sum(dim=0)  # 列和 = 予測件数
        true_cnt = cm.sum(dim=1)  # 行和 = 真値件数 (support)

        precision = torch.where(pred_cnt > 0, tp / pred_cnt.clamp(min=1), torch.zeros_like(tp))
        recall    = torch.where(true_cnt > 0, tp / true_cnt.clamp(min=1), torch.zeros_like(tp))
        denom     = precision + recall
        f1        = torch.where(denom > 0, 2 * precision * recall / denom.clamp(min=1e-12), torch.zeros_like(tp))

        report = pd.DataFrame({
            'precision': precision.numpy(), 'recall': recall.numpy(),
            'f1': f1.numpy(), 'support': true_cnt.long().numpy(),
        }, index=list(self.CLASS_NAMES))

        total = int(true_cnt.sum().item())
        weights = (true_cnt / total).numpy() if total > 0 else None
        metrics = ['precision', 'recall', 'f1']
        report.loc['macro avg', metrics] = report.loc[list(self.CLASS_NAMES), metrics].mean().values
        report.loc['weighted avg', metrics] = (
            (report.loc[list(self.CLASS_NAMES), metrics].values * weights[:, None]).sum(axis=0)
            if weights is not None else 0.0
        )
        report.loc[['macro avg', 'weighted avg'], 'support'] = total
        report['support'] = report['support'].astype(int)
        return report


    def print_classification_report(self, report: Optional[pd.DataFrame] = None) -> None:
        report = self.classification_report() if report is None else report
        print(f"{CYAN}[Classification Report]{END}")
        print(f"  {'':>12s}{'precision':>11s}{'recall':>11s}{'f1-score':>11s}{'support':>11s}")
        for name, row in report.iterrows():
            if name == 'macro avg':
                print()
            print(f"  {name:>12s}{row['precision']:>11.4f}{row['recall']:>11.4f}{row['f1']:>11.4f}{int(row['support']):>11d}")


    def plot_confusion_matrix(self, path: Optional[str] = None) -> str:
        """混同行列 (行=真値, 列=予測) を表示し, PNG で保存する. 保存先パスを返す."""
        assert self.confusion is not None, "Call simulate() first."
        cm = self.confusion.numpy()
        names = self.CLASS_NAMES

        # コンソール出力
        print(f"{CYAN}[Confusion Matrix] rows=true, cols=pred{END}")
        print("  " + " " * 6 + "".join(f"{n:>10s}" for n in names))
        for name, row in zip(names, cm):
            print(f"  {name:>6s}" + "".join(f"{v:>10d}" for v in row))

        # 図 (セル内に件数と行方向の割合 = recall を表示)
        row_sum = cm.sum(axis=1, keepdims=True)
        ratio = cm / row_sum.clip(min=1)
        fig, ax = plt.subplots(figsize=(5, 4.5))
        im = ax.imshow(ratio, cmap='Blues', vmin=0.0, vmax=1.0)
        fig.colorbar(im, ax=ax, label='ratio (row-normalized)')
        ax.set_xticks(range(len(names)), labels=names)
        ax.set_yticks(range(len(names)), labels=names)
        ax.set_xlabel('Predicted')
        ax.set_ylabel('True')
        ax.set_title(f'Confusion Matrix (idx {self.eval_split[0]}-{self.eval_split[1]})')
        for i in range(len(names)):
            for j in range(len(names)):
                ax.text(j, i, f"{cm[i, j]}\n({ratio[i, j]:.1%})", ha='center', va='center',
                        color='white' if ratio[i, j] > 0.5 else 'black')
        fig.tight_layout()

        # 保存してから表示 (show はウィンドウを閉じるまでブロックするため, 先に保存しておく)
        path = path or os.path.join(self.save_eval_dir, "confusion_matrix.png")
        fig.savefig(path, dpi=150)
        print(f"Saved confusion matrix: {path}")
        plt.close(fig)
        return path


    def save(self, path: Optional[str] = None) -> str:
        """日次結果を Parquet に保存する."""
        assert self.daily is not None, "Call evaluate() first."
        path = path or os.path.join(self.save_eval_dir, "eval_daily.parquet")
        self.daily.to_parquet(path, index=False)
        if self.confusion is not None:
            self.classification_report().to_csv(
                os.path.join(os.path.dirname(path) or ".", "classification_report.csv"))
        return path