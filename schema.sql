-- One historical window per database. Each page and its checkpoint commit together.
CREATE TABLE IF NOT EXISTS blocks (
    height INTEGER PRIMARY KEY CHECK (height BETWEEN 839970 AND 840029),
    timestamp INTEGER NOT NULL CHECK (timestamp > 0),
    tx_count INTEGER NOT NULL CHECK (tx_count > 0),
    weight INTEGER NOT NULL CHECK (weight > 0)
);
CREATE TABLE IF NOT EXISTS checkpoint (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    next_height INTEGER NOT NULL CHECK (next_height BETWEEN 839970 AND 840030)
);
INSERT OR IGNORE INTO checkpoint VALUES (1, 839970);

-- A published snapshot and its pending notification share one transaction.
CREATE TABLE IF NOT EXISTS releases (
    event TEXT PRIMARY KEY,
    total INTEGER NOT NULL CHECK (total > 0)
);
CREATE TABLE IF NOT EXISTS jobs (
    event TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    state TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    due INTEGER NOT NULL
);
