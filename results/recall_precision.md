# Memory recall precision

Precision@3 over 35 seeded companies (AAPL, ADBE, ADSK, AMAT, AMD, AMZN, ANET, AVGO, CRM, CRWD, CSCO, DDOG, GOOG, IBM, INTC, INTU, KLAC, LRCX, MDB, META, MSFT, MU, NET, NOW, NVDA, ORCL, PANW, PLTR, QCOM, SHOP, SNOW, TSLA, TXN, UBER, WDAY). Labels come from each record's `chunk_key` (the 10-K section it was cut from), not from a model: a hit is relevant when it was cut from the section that answers the topic (business; risk factors; outlook and developments: MD&A). The ticker is a hard filter, as in the Challenge 7 run.

| Topic | Queries | Hits | Relevant | Precision |
|---|---|---|---|---|
| business overview, segments and revenue | 35 | 105 | 18 | 0.171 |
| risk factors | 35 | 105 | 103 | 0.981 |
| management outlook, guidance and recent developments | 35 | 105 | 93 | 0.886 |

**Overall precision@3: 0.679** (214 of 315 hits).
