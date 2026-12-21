import os
import torch
import scripts.datap.graph.const as c
from scripts.datap.graph.dataset import MarketDataset
from model.model import MarketHGTModel
from torch.nn import CrossEntropyLoss
import argparse
from model.helper_eval.totalling import Evaluation
    

def main(args: argparse.Namespace):
        
    if args.model_id is None:
        parser.error("--eval requires --model-id.")
    
    with open(f'save_models/{args.model_id}/params.json', 'r') as f:
        params = eval(f.read())
    
    if not os.path.isdir(os.path.join("eval_data", args.model_id)):
        os.makedirs(os.path.join("eval_data", args.model_id))

    eval_split = c.EVAL_SPLIT
    save_eval_dir  = os.path.join("eval_data", args.model_id)
    load_model_dir = os.path.join("save_models", args.model_id)
    dataset = MarketDataset(root=params['ds_root'])
    
    
    model = MarketHGTModel(
        in_hid          = params['in_hid'],
        out_hid         = params['out_hid'],
        num_head        = params['num_head'],
        dropout         = params['dropout'],
        num_layers      = params['num_layer'],
        bidirectional   = True if params['bidirectional'] == 'true' else False,
        only_gru        = args.only_gru,
        only_hgt        = args.only_hgt
    ).to(c.DEVICE)
    
    
    pkg = torch.load(os.path.join(load_model_dir, "best_model.pt"), map_location=c.DEVICE)
    # best_model.pt は {"model": state_dict, "optimizer": state_dict} 形式.
    # simpleLinear (linear.*) は後から追加した層で旧チェックポイントには無く, only_hgt でなければ forward で使われないので欠損を許容する.
    # それ以外の欠損/余剰キーは「重みが読み込まれずランダム初期化のまま」になるのでエラーにする.
    res = model.load_state_dict(pkg["model"], strict=False)
    allowed_missing = () if args.only_hgt else ("linear.",)
    bad_missing = [k for k in res.missing_keys if not k.startswith(allowed_missing)]
    if bad_missing or res.unexpected_keys:
        raise RuntimeError(f"state_dict mismatch. missing={bad_missing}, unexpected={res.unexpected_keys}")
    
    criterion = CrossEntropyLoss()
    evaluation = Evaluation(model, dataset, criterion=criterion, eval_split=eval_split, save_eval_dir=save_eval_dir, top_k=args.top_k)
    evaluation.evaluate()
    print(f"Saved daily results: {evaluation.save()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Evaluate the MarketHGTModel.")
    parser.add_argument('--model-id', type=str, required=True, help="Path to the dataset root directory.")
    parser.add_argument('--top-k'     , type=int  , default=20    , help="Number of stocks for long/short portfolio in evaluation.")
    parser.add_argument('--only-gru', action='store_true', help="Use only GRU without HGTConv.")
    parser.add_argument('--only-hgt', action='store_true', help="Use only HGTConv without GRU.")
    args = parser.parse_args()
    main(args)