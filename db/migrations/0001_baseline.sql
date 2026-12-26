-- 0001 baseline: extensions needed by the PRD (Appendix: Sections 11 and 14)
-- vector   : policy passage embeddings (pgvector)
-- citext   : case-insensitive email for app_user
-- pgcrypto : gen_random_uuid()

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
