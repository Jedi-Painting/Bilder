CREATE TABLE IF NOT EXISTS stimmen (
  bild    TEXT    NOT NULL,
  kennung TEXT    NOT NULL,   -- gesalzener Hash der IP-Adresse, keine Klar-IP
  wert    INTEGER NOT NULL,   -- 1 = gefällt, -1 = gefällt nicht
  zeit    INTEGER NOT NULL,
  PRIMARY KEY (bild, kennung)
);

CREATE TABLE IF NOT EXISTS kommentare (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  bild        TEXT    NOT NULL,
  name        TEXT    NOT NULL,
  text        TEXT    NOT NULL,
  zeit        INTEGER NOT NULL,
  freigegeben INTEGER NOT NULL DEFAULT 0,
  kennung     TEXT
);

CREATE INDEX IF NOT EXISTS kommentare_bild ON kommentare (bild, freigegeben);

-- Besucherzähler: je Tag und Besucher eine Zeile; die Kennung wechselt täglich
CREATE TABLE IF NOT EXISTS besuche (
  tag     TEXT    NOT NULL,   -- JJJJ-MM-TT
  kennung TEXT    NOT NULL,
  aufrufe INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (tag, kennung)
);
