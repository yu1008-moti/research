import model.conv as conv
import scripts.datap.graph.const as c
from itertools import compress
from torch_geometric.data import HeteroData
from torch.nn.functional import softmax

from torch import nn
import torch
from typing import Dict, List, Tuple
from torch.nn.utils.rnn import pack_padded_sequence, pad_packed_sequence

DEVICE = c.DEVICE

def get_data_attr(data:HeteroData):
    nts = c.HETERO_NODE_TYPES
    batch = torch.cat([
        data[nt].batch if 'batch' in data[nt] else torch.zeros(data[nt].num_nodes, dtype=torch.long)
        for nt in nts
    ])                                                     # 型順
    ntIDs   = torch.cat([data[nt].ntID    for nt in nts])  # 型順
    seq_len = torch.cat([data[nt].seq_len for nt in nts])  # 型順

    order   = torch.argsort(batch * len(nts) + ntIDs.long(), stable=True)  # → グラフ順
    ntIDs   = ntIDs[order].to(c.DEVICE)
    seq_len = seq_len[order].to('cpu')
    
    x          = [data[node_type].x for node_type in c.HETERO_NODE_TYPES] # becuase of different input dimension for each node type
    target     = data['stock'].target.to(c.DEVICE)
    ntIDs_cpu  = ntIDs.to('cpu')
    edge_index = torch.cat([data[edge_type].edge_index for edge_type in c.HETERO_EDGE_UNIT.keys()], dim=1).to(c.DEVICE)
    etIDs      = torch.cat([data[edge_type].etID       for edge_type in c.HETERO_EDGE_UNIT.keys()], dim=0).to(c.DEVICE)

    return x, seq_len, edge_index, ntIDs, ntIDs_cpu, etIDs, target

class Classifier(nn.Module):
    def __init__(self, in_hid:int):
        super().__init__()
        self.classifier = nn.Linear(in_hid, len(c.CLASS_LABELS))  # 出力次元 = クラス数 (const.CLASS_LABELS)
        # self.softmax = nn.Softmax(dim=1)  # Softmax for multi-class classification

    def forward(self, h):
        return self.classifier(h)


class simpleLinear(nn.Module):
    def __init__(self, hidden_size: int):
        super().__init__()
        self.hidden_size = hidden_size
        self.node_type_input_num = c.NODE_TYPE_INPUT_NUM
        self.linear = nn.ModuleList([
            nn.Linear(
                in_dim,
                self.hidden_size,
            ) 
            for in_dim in self.node_type_input_num.values()
        ])

    def forward(self, x, ntIDs_cpu):
        emb = torch.zeros(len(x[0])+len(x[1])+len(x[2])+len(x[3]), self.hidden_size, device=DEVICE)
        for ntID in c.HETERO_NODE_ID.values():
            idx = ntIDs_cpu == ntID
            x_nt = x[ntID].to(DEVICE)
            x_now = x_nt[:, -1]
            emb[idx] = self.linear[ntID](x_now)
        return emb


class myGRU(nn.Module):
    def __init__(self, hidden_size: int, bidirectional: bool = False):
        super().__init__()
        self.node_type_input_num = c.NODE_TYPE_INPUT_NUM
        self.hidden_size = hidden_size
        self.bidirectional = bidirectional
        
        self.linear_layers = nn.ModuleList([
            nn.Linear(hidden_size*2, hidden_size)
            for _ in range(len(self.node_type_input_num))  # Create a linear layer for each node type
        ])

        self.GRUs = nn.ModuleList([
            nn.GRU(
                in_dim,
                self.hidden_size,
                batch_first=True,
                bidirectional=bidirectional
            ) 
            for in_dim in self.node_type_input_num.values()
        ])

    def forward(self, x:List[torch.Tensor], seq_len:List[torch.Tensor], ntIDs_cpu: torch.Tensor) -> torch.Tensor:

        emb = torch.zeros(len(x[0])+len(x[1])+len(x[2])+len(x[3]), self.hidden_size, device=DEVICE)

        for ntID in c.HETERO_NODE_ID.values():
            # empty = seq_len[node_type] == 0
            idx = ntIDs_cpu == ntID
            lens = seq_len[idx].clamp(min=1, max=25) #.to('cpu')  # Ensure lengths are at least 1 and at most 25
            x_nt = x[ntID].to(DEVICE)
            packed = pack_padded_sequence(x_nt, lens, batch_first=True, enforce_sorted=False)
            assert packed.sorted_indices is not None, "Packed sequence does not have sorted indices"
            _, h_n = self.GRUs[ntID](packed) # return is (output, hidden-state), we only need the hidden state
            if self.bidirectional:
                h = torch.cat([h_n[-2], h_n[-1]], dim=-1)
                h = self.linear_layers[ntID](h)  # Apply linear layer to reduce dimension
            else:
                h = h_n[-1]
            emb[idx] = h

        return emb


class MarketHGTModel(nn.Module):
    def __init__(
            self, in_hid:int, out_hid:int, num_head:int, num_layers:int, dropout:float, bidirectional: bool = False, only_gru: bool = False, only_hgt: bool = False):
        super().__init__()

        self.gru = myGRU(out_hid, bidirectional)
        self.linear = simpleLinear(out_hid)
        self.hgt_conv = conv.GNNModel(in_hid, out_hid, num_head, num_layers, dropout)
        self.classifier = Classifier(out_hid)
        self.only_hgt = only_hgt
        self.only_gru = only_gru
        # z-score 用の統計量 (学習データから set_scaler で設定). buffer なので state_dict に保存され, 評価時も同じ値が使われる.
        for nt, dim in c.NODE_TYPE_INPUT_NUM.items():
            self.register_buffer(f"x_mean_{nt}", torch.zeros(dim))
            self.register_buffer(f"x_std_{nt}" , torch.ones(dim))

    def set_scaler(self, scaler: Dict[str, Tuple[torch.Tensor, torch.Tensor]]) -> None:
        for nt, (mean, std) in scaler.items():
            getattr(self, f"x_mean_{nt}").copy_(mean)
            getattr(self, f"x_std_{nt}").copy_(std)

    def forward(self, data:HeteroData):
        # Get the data attributes
        x, seq_len, edge_index, ntIDs, ntIDs_cpu, etIDs, target = get_data_attr(data)

        # asinh は dataset.get で適用済み. ここでは z-score 正規化のみ行う.
        for i, nt in enumerate(c.HETERO_NODE_TYPES):
            x[i] = (x[i].to(DEVICE) - getattr(self, f"x_mean_{nt}")) / getattr(self, f"x_std_{nt}")

        # Pass through GRU
        if self.only_hgt:
            h = self.linear(x, ntIDs_cpu)  # Assuming node_type_i represents the node types for GRU
        else:
            h = self.gru(x, seq_len, ntIDs_cpu)  # Assuming node_type_i represents the node types for GRU
        # Pass through HGTConv
        if not self.only_gru:
            h = self.hgt_conv(h, edge_index, ntIDs, etIDs)
        # h = self.hgt_conv(h, edge_index, ntIDs, etIDs)

        h = h[ntIDs==0][target==1]  # Select only the nodes that are targets for classification
        
        # Pass through classifier
        return self.classifier(h)  # Assuming classifier takes x and target for loss computation