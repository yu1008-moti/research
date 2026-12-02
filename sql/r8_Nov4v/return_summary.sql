create or replace temp table HGT_GRU as (
    select 
        tID, 
        accuracy as 'HGT+GRU_ACC', 
        precision_pos as 'HGT+GRU_PRE(POS)', precision_neg as 'HGT+GRU_PRE(NEG)', 
        recall_pos    as 'HGT+GRU_REC(POS)', recall_neg    as 'HGT+GRU_REC(NEG)',
        f1_pos        as 'HGT+GRU_F1(POS)' , f1_neg        as 'HGT+GRU_F1(NEG)',
        r_long as 'HGT+GRU(L)', 
        r_short as 'HGT+GRU(S)', 
        r_long_short as 'HGT+GRU(LS)' 
    from read_csv('save_models\20261127_024449\eval_daily.csv')
);

create or replace temp table HGT as (
    select 
        tID, 
        accuracy as 'HGT_ACC', 
        precision_pos as 'HGT_PRE(POS)', precision_neg as 'HGT_PRE(NEG)', 
        recall_pos    as 'HGT_REC(POS)', recall_neg    as 'HGT_REC(NEG)',
        f1_pos        as 'HGT_F1(POS)' , f1_neg        as 'HGT_F1(NEG)',
        r_long as 'HGT(L)', 
        r_short as 'HGT(S)', 
        r_long_short as 'HGT(LS)' 
    from read_csv('save_models\20261128_115026\eval_daily.csv')
);

create or replace temp table GRU as (
    select 
        tID, 
        accuracy as 'GRU_ACC', 
        precision_pos as 'GRU_PRE(POS)', precision_neg as 'GRU_PRE(NEG)', 
        recall_pos    as 'GRU_REC(POS)', recall_neg    as 'GRU_REC(NEG)',
        f1_pos        as 'GRU_F1(POS)' , f1_neg        as 'GRU_F1(NEG)',
        r_long as 'GRU(L)', 
        r_short as 'GRU(S)', 
        r_long_short as 'GRU(LS)' 
    from read_csv('save_models\20261128_001009\eval_daily.csv')
);

create or replace temp table TOPIX as (
    select 
        tID, 
        r as topix 
    from read_csv('db/synthesis/r8_Nov4v/comp_r.csv')
);

create or replace temp table return_summary as (
    select
        t.tID,
        t.topix as TOPIX,
        hg.* exclude(tID),
        h.*  exclude(tID),
        g.*  exclude(tID)
    from TOPIX as t
    join HGT_GRU as hg on t.tID = hg.tID
    join HGT as h on t.tID = h.tID
    join GRU as g on t.tID = g.tID
);

copy return_summary to './return_summary.csv' (header, delimiter ',');
