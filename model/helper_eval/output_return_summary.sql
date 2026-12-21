
-- current directory: */research/r8_Nov4v/ (local PC: */research/)

create temp table gru_hgt as (
    select 
        TID, 
        accuracy        as "HGT+GRU_ACC",
        precision_pos   as "HGT+GRU_PRE(POS)",
        recall_pos      as "HGT+GRU_REC(POS)",
        f1_pos          as "HGT+GRU_F1(POS)",
        precision_neg   as "HGT+GRU_PRE(NEG)",
        recall_neg      as "HGT+GRU_REC(NEG)",
        f1_neg          as "HGT+GRU_F1(NEG)",
        r_long          as "HGT+GRU(L)",
        r_short         as "HGT+GRU(S)",
        r_long_short    as "HGT+GRU(LS)"
    from 'eval_data\${gru_hgt_id}\eval_daily.parquet'
);
create temp table gru as (
    select 
        TID, 
        accuracy        as "GRU_ACC",
        precision_pos   as "GRU_PRE(POS)",
        recall_pos      as "GRU_REC(POS)",
        f1_pos          as "GRU_F1(POS)",
        precision_neg   as "GRU_PRE(NEG)",
        recall_neg      as "GRU_REC(NEG)",
        f1_neg          as "GRU_F1(NEG)",
        r_long          as "GRU(L)",
        r_short         as "GRU(S)",
        r_long_short    as "GRU(LS)"
    from 'eval_data\${gru_id}\eval_daily.parquet'
);
create temp table hgt as (
    select 
        TID,
        accuracy        as "HGT_ACC",
        precision_pos   as "HGT_PRE(POS)",
        recall_pos      as "HGT_REC(POS)",
        f1_pos          as "HGT_F1(POS)",
        precision_neg   as "HGT_PRE(NEG)",
        recall_neg      as "HGT_REC(NEG)",
        f1_neg          as "HGT_F1(NEG)",
        r_long          as "HGT(L)",
        r_short         as "HGT(S)",
        r_long_short    as "HGT(LS)"
    from 'eval_data\${hgt_id}\eval_daily.parquet'
);
attach 'db\synthesis\r8_Nov4v\r8_Nov4v.dev.duckdb' as dev;
attach 'db\synthesis\r8_Nov4v\r8_Nov4v.act.duckdb' as act;
create temp table topix as (
    select *
    from (
        select 
            tID, (lag(C, -1) over())/C -1 as "TOPIX"
        from act.nodes.mktidx 
        where cID=5969
    )
    where tID>=3588 and tID <= 4078
);
detach dev;
detach act;

copy (
    select * from gru_hgt
    join gru   using (tID)
    join hgt   using (tID)
    join topix using (tID)
) to '${return_summary_path}' (header, delimiter ',');
