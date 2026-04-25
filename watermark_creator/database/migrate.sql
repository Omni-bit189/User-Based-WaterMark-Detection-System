-- Run this migration if you already have the users table without the unique_id column.
-- psql -U mainuser -d postgres -f migrate.sql

-- Enable pgcrypto extension if not already enabled
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- Add the unique_id column if it doesn't exist
ALTER TABLE users ADD COLUMN IF NOT EXISTS unique_id VARCHAR(16);

-- Backfill existing rows: generate unique_id from password using SHA-256
UPDATE users 
SET unique_id = SUBSTRING(encode(digest(password, 'sha256'), 'hex') FROM 1 FOR 12)
WHERE unique_id IS NULL;

-- Now make the column NOT NULL and UNIQUE
ALTER TABLE users ALTER COLUMN unique_id SET NOT NULL;

-- Add unique constraint if not exists
DO $$ 
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'users_unique_id_key') THEN
        ALTER TABLE users ADD CONSTRAINT users_unique_id_key UNIQUE (unique_id);
    END IF;
END $$;
