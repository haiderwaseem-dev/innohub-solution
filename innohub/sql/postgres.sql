CREATE TABLE IF NOT EXISTS products (
    product_id TEXT PRIMARY KEY, product_name TEXT NOT NULL,
    category TEXT NOT NULL, form TEXT NOT NULL, active_ingredient TEXT NOT NULL,
    launch_date TEXT
);
CREATE TABLE IF NOT EXISTS campaigns (
    campaign_id TEXT PRIMARY KEY, product_id TEXT NOT NULL REFERENCES products,
    campaign_name TEXT NOT NULL, start_date TEXT, end_date TEXT,
    budget_eur INTEGER, target_age TEXT
);
CREATE TABLE IF NOT EXISTS posts (
    post_id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL REFERENCES campaigns,
    platform TEXT NOT NULL, published_at TEXT, impressions INTEGER, likes INTEGER
);
CREATE TABLE IF NOT EXISTS comments (
    comment_id TEXT PRIMARY KEY, source_post_id TEXT NOT NULL,
    post_id TEXT REFERENCES posts, author_handle TEXT NOT NULL,
    created_at TEXT NOT NULL, edited_at TEXT, comment_text TEXT, likes INTEGER,
    CHECK (post_id IS NULL OR post_id = source_post_id)
);
CREATE INDEX IF NOT EXISTS comments_source_post ON comments(source_post_id);

CREATE TABLE IF NOT EXISTS classifications (
    comment_id TEXT PRIMARY KEY REFERENCES comments ON DELETE CASCADE,
    input_hash TEXT NOT NULL,
    topic TEXT NOT NULL CHECK (topic IN (
        'effect','side_effect','price_availability','usage_question','other','spam'
    )),
    sentiment TEXT NOT NULL CHECK (sentiment IN ('positive','neutral','negative')),
    side_effect_flag INTEGER NOT NULL CHECK (side_effect_flag IN (0,1)),
    reason TEXT NOT NULL,
    CHECK ((topic = 'side_effect') = (side_effect_flag = 1))
);
CREATE OR REPLACE FUNCTION invalidate_comment_label() RETURNS trigger LANGUAGE plpgsql AS $body$
BEGIN
    DELETE FROM classifications WHERE comment_id = NEW.comment_id;
    RETURN NEW;
END;
$body$;
CREATE OR REPLACE TRIGGER invalidate_comment_classification
AFTER UPDATE OF comment_text ON comments
FOR EACH ROW WHEN (OLD.comment_text IS DISTINCT FROM NEW.comment_text)
EXECUTE FUNCTION invalidate_comment_label();

CREATE TABLE IF NOT EXISTS fda_queries (
    ingredient TEXT PRIMARY KEY, search TEXT NOT NULL,
    retrieved_at TEXT NOT NULL, dataset_updated TEXT
);
CREATE TABLE IF NOT EXISTS fda_reactions (
    ingredient TEXT NOT NULL REFERENCES fda_queries ON DELETE CASCADE,
    rank INTEGER NOT NULL, reaction TEXT NOT NULL, report_count INTEGER NOT NULL,
    PRIMARY KEY (ingredient, rank)
);
