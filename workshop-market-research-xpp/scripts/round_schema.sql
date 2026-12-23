CREATE TABLE IF NOT EXISTS round_study (
    id INTEGER PRIMARY KEY CHECK(id=1), category_id TEXT NOT NULL, category TEXT NOT NULL,
    site TEXT NOT NULL, start_month TEXT NOT NULL, end_month TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS round_definition (
    version TEXT PRIMARY KEY, defined_on TEXT NOT NULL, definition TEXT NOT NULL,
    examples TEXT NOT NULL, from_round INTEGER NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS round_batch (
    round INTEGER PRIMARY KEY, month TEXT NOT NULL, version TEXT NOT NULL REFERENCES round_definition,
    planned INTEGER NOT NULL DEFAULT 0, expanded INTEGER NOT NULL DEFAULT 0,
    user_state TEXT NOT NULL DEFAULT 'active', reason TEXT
);
CREATE TABLE IF NOT EXISTS round_word (
    round INTEGER NOT NULL REFERENCES round_batch, word_key TEXT NOT NULL,
    keyword TEXT NOT NULL, chinese TEXT, hits INTEGER, sample INTEGER,
    PRIMARY KEY (round,word_key)
);
CREATE TABLE IF NOT EXISTS round_call (
    id TEXT PRIMARY KEY, operation TEXT NOT NULL, cache_key TEXT NOT NULL, request TEXT NOT NULL,
    context TEXT NOT NULL, attempt INTEGER NOT NULL, state TEXT NOT NULL,
    queried_on TEXT, points INTEGER, raw_hash TEXT, error TEXT,
    UNIQUE (cache_key,attempt)
);
CREATE UNIQUE INDEX IF NOT EXISTS round_call_active ON round_call(cache_key)
    WHERE state IN ('submitted','saved');
CREATE TABLE IF NOT EXISTS round_search (
    round INTEGER NOT NULL, word_key TEXT NOT NULL, call_id TEXT NOT NULL REFERENCES round_call,
    returned INTEGER NOT NULL, ranked INTEGER NOT NULL,
    PRIMARY KEY (round,word_key), FOREIGN KEY (round,word_key) REFERENCES round_word
);
CREATE TABLE IF NOT EXISTS round_product (
    site TEXT NOT NULL, asin TEXT NOT NULL, first_round INTEGER NOT NULL REFERENCES round_batch,
    PRIMARY KEY (site,asin)
);
CREATE TABLE IF NOT EXISTS round_hit (
    round INTEGER NOT NULL, word_key TEXT NOT NULL, site TEXT NOT NULL, asin TEXT NOT NULL,
    row_no INTEGER NOT NULL, price REAL, currency TEXT, provider_data TEXT NOT NULL,
    PRIMARY KEY (round,word_key,row_no), FOREIGN KEY (round,word_key) REFERENCES round_search,
    FOREIGN KEY (site,asin) REFERENCES round_product
);
CREATE INDEX IF NOT EXISTS round_hit_product ON round_hit(site,asin);
CREATE TABLE IF NOT EXISTS round_rank (
    round INTEGER NOT NULL, word_key TEXT NOT NULL, row_no INTEGER NOT NULL, rank_no INTEGER NOT NULL,
    rank_date TEXT NOT NULL, rank INTEGER NOT NULL,
    PRIMARY KEY (round,word_key,row_no,rank_no),
    FOREIGN KEY (round,word_key,row_no) REFERENCES round_hit
);
CREATE TABLE IF NOT EXISTS round_copy (
    round INTEGER NOT NULL REFERENCES round_batch, site TEXT NOT NULL, asin TEXT NOT NULL,
    pass_no INTEGER NOT NULL, captured_on TEXT NOT NULL, raw_hash TEXT NOT NULL,
    title TEXT, highlight TEXT, bullets TEXT NOT NULL, reason TEXT, locator INTEGER NOT NULL,
    PRIMARY KEY (round,site,asin,pass_no), FOREIGN KEY (site,asin) REFERENCES round_product
);
CREATE TABLE IF NOT EXISTS round_judgment (
    round INTEGER NOT NULL REFERENCES round_batch, site TEXT NOT NULL, asin TEXT NOT NULL,
    revision INTEGER NOT NULL, label TEXT NOT NULL, reason TEXT NOT NULL,
    author TEXT NOT NULL, raw_hash TEXT,
    PRIMARY KEY (round,site,asin,revision), FOREIGN KEY (site,asin) REFERENCES round_product
);
CREATE TABLE IF NOT EXISTS round_sample (
    round INTEGER NOT NULL REFERENCES round_batch, word_key TEXT NOT NULL,
    site TEXT NOT NULL, asin TEXT NOT NULL, source_rank INTEGER NOT NULL, rank_date TEXT NOT NULL,
    PRIMARY KEY (round,word_key,site,asin), FOREIGN KEY (round,word_key) REFERENCES round_word,
    FOREIGN KEY (site,asin) REFERENCES round_product
);
CREATE TABLE IF NOT EXISTS round_reverse (
    call_id TEXT NOT NULL REFERENCES round_call, row_no INTEGER NOT NULL,
    word_key TEXT NOT NULL, keyword TEXT NOT NULL, chinese TEXT, raw TEXT NOT NULL,
    PRIMARY KEY (call_id,row_no)
);
CREATE TABLE IF NOT EXISTS round_aba (
    site TEXT NOT NULL, word_key TEXT NOT NULL, keyword TEXT NOT NULL,
    week_start TEXT NOT NULL, week_end TEXT NOT NULL, raw TEXT, call_id TEXT NOT NULL REFERENCES round_call,
    PRIMARY KEY (site,word_key,week_start)
);
CREATE TABLE IF NOT EXISTS round_sales (
    site TEXT NOT NULL, asin TEXT NOT NULL, month TEXT NOT NULL, kind TEXT NOT NULL,
    query_asin TEXT NOT NULL, currency TEXT, units REAL, revenue REAL, call_id TEXT NOT NULL REFERENCES round_call,
    PRIMARY KEY (site,asin,month,kind,query_asin)
);
