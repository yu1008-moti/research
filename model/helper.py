import os
import torch
from typing import Tuple, List, Optional
import matplotlib.pyplot as plt 
from torch_geometric.loader import DataLoader
from schedulefree import RAdamScheduleFree
import random
import duckdb as db
import pandas as pd

import scripts.datap.graph.const as c
from scripts.datap.graph.dataset import MarketDataset

GREEN = '\033[92m'
MAGENTA = '\033[95m'
CYAN = '\033[96m'
END = '\033[0m'

MyScaler = dict[str, dict[Tuple[int, str], dict[str, float]]]

SAVE_MODELS_DIR = "save_models"


def get_model_dir(model_id: str) -> str:
    """save_models/<model_id>/ を作成して返す. モデルに関する全出力の保存先."""
    path = os.path.join(SAVE_MODELS_DIR, str(model_id))
    os.makedirs(path, exist_ok=True)
    return path


class EarlyStopping:

    def __init__(self, model_dir: str, patience: int = 10):
        self.patience = patience
        self.counter = 0
        self.best_loss = float('inf')
        self.early_stop = False
        self.save_path = os.path.join(model_dir, "best_model.pt")


    def __call__(self, val_loss: float, model: torch.nn.Module, optimizer: RAdamScheduleFree) -> None:
        if val_loss < self.best_loss:
            self.best_loss = val_loss
            self.counter = 0
            self.checkpoint(model, optimizer=optimizer, path=self.save_path)
        else:
            self.counter += 1
            if self.counter >= self.patience: # case(2): using patience
                self.early_stop = True
                print(f"Early stopping triggered by patience")


    def checkpoint(self, model: torch.nn.Module, optimizer: RAdamScheduleFree, path: str):
        if self.best_loss < float('inf'):
            torch.save({"model": model.state_dict(), "optimizer": optimizer.state_dict()}, path)
            print(f"Model checkpoint saved with validation loss: {self.best_loss}")


class RealTimePlot:

    def __init__(self, model_dir: str):
        self.model_dir = model_dir
        self.train_losses = []
        self.valid_losses = []
        plt.ion()  # Turn on interactive mode
        self.fig, self.ax = plt.subplots()
        plt.show(block=False)  # ウィンドウを学習開始時点で表示する
        plt.pause(0.1)


    def update(self, train_loss: float, valid_loss: float):
        self.train_losses.append(train_loss)
        self.valid_losses.append(valid_loss)
        self.ax.clear()
        self.ax.plot(range(1, len(self.train_losses) + 1), self.train_losses, label='Train Loss')
        self.ax.plot(range(1, len(self.valid_losses) + 1), self.valid_losses, label='Valid Loss')
        self.ax.set_xlabel('Epoch')
        self.ax.set_ylabel('Loss')
        self.ax.set_title('Training and Validation Loss')
        self.ax.legend()
        self.fig.canvas.draw_idle()
        self.fig.canvas.flush_events()
        plt.pause(0.1)  # GUIイベントを処理して再描画させる


    def close(self):
        plt.savefig(os.path.join(self.model_dir, "loss_plot.png"))
        plt.ioff()  # Turn off interactive mode
        plt.show()
        

class SampledMarketDataLoader:

    def __init__(self, dataset: MarketDataset, batch_size: int, train_ds_range: Tuple[int, int], valid_ds_range: Tuple[int, int], k: int = 100):
        self.dataset = dataset
        self.batch_size = batch_size
        self.train_range = list(range(train_ds_range[0], train_ds_range[1]))
        self.valid_range = list(range(valid_ds_range[0], valid_ds_range[1]))
        self.k = k


    def _get_train_indices(self) -> List[int]: # not used
        train_indices = random.sample(self.train_range, self.k)
        return train_indices


    @staticmethod
    def compute_scaler(dl: DataLoader) -> dict[str, Tuple[torch.Tensor, torch.Tensor]]:
        """学習データ全体から, ノード型ごと・特徴量ごとの mean / std を求める (padding 部分は除外).

        DataLoader が返すバッチは毎回ディスクから読み直されるため, バッチを書き換えても正規化は残らない.
        そこで統計量だけをここで求め, 正規化はモデル側 (MarketHGTModel.forward) で毎回行う.
        """
        acc = {nt: [0.0, 0.0, 0.0] for nt in c.HETERO_NODE_TYPES}  # [件数, 和, 二乗和]
        for d in dl:
            for nt in c.HETERO_NODE_TYPES:
                x = d[nt].x.double()                                                 # [N, L, F]
                valid = torch.arange(x.size(1))[None, :] < d[nt].seq_len[:, None]    # [N, L] padding 以外
                v = x[valid]                                                         # [n, F]
                acc[nt][0] += v.size(0)
                acc[nt][1] = acc[nt][1] + v.sum(dim=0)
                acc[nt][2] = acc[nt][2] + (v ** 2).sum(dim=0)
        scaler = {}
        for nt, (n, s, ss) in acc.items():
            mean = s / max(n, 1)
            std = (ss / max(n, 1) - mean ** 2).clamp(min=0).sqrt().clamp(min=1e-6)
            scaler[nt] = (mean.float(), std.float())
        print(f"{GREEN}[train] z-score scaler computed from training data{END}")
        return scaler

    def get_loader(self) -> Tuple[DataLoader, DataLoader, dict[str, Tuple[torch.Tensor, torch.Tensor]]]:
        train_dataset = self.dataset.index_select(self.train_range)
        valid_dataset = self.dataset.index_select(self.valid_range)
        train_loader = DataLoader(train_dataset, batch_size=self.batch_size, shuffle=True , pin_memory=True, num_workers=4)
        valid_loader = DataLoader(valid_dataset, batch_size=self.batch_size, shuffle=False, pin_memory=True, num_workers=4)
        scaler = self.compute_scaler(train_loader)
        return train_loader, valid_loader, scaler