-- Run this script using:
-- psql -U postgres -d watermark_tester -f database\init.sql

-- Create table to store users
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    username VARCHAR(100) UNIQUE NOT NULL,
    password VARCHAR(255) NOT NULL,
    unique_id VARCHAR(16) UNIQUE NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- Grant necessary permissions to mainuser so the backend can modify the table
GRANT ALL PRIVILEGES ON TABLE users TO mainuser;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO mainuser;

-- Insert a default user for testing the login functionality.
-- Username: mainuser, Password: helloworld (hashed below)
-- unique_id is first 12 chars of SHA-256 hex of the password
INSERT INTO users (username, password, unique_id) 
VALUES ('mainuser', '936a185caaa266bb9cbe981e9e05cb78cd732b0b3280eb944412bb6f8f8f07af', '936a185caaa2')
ON CONFLICT (username) DO NOTHING;
