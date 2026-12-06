CREATE TABLE users (
    id uuid PRIMARY KEY,
    email text NOT NULL,
    password_hash text NOT NULL,
    role text NOT NULL CHECK (role IN ('user', 'admin')),
    auth_version integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT users_email_normalized CHECK (email = lower(email)),
    CONSTRAINT users_email_unique UNIQUE (email)
);

CREATE TABLE user_preferences (
    user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    theme text NOT NULL CHECK (theme IN ('crypto-man', 'crypto-girl')),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE login_attempts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email text NOT NULL,
    success boolean NOT NULL,
    ip_address inet,
    attempted_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX login_attempts_email_time_idx
    ON login_attempts (email, attempted_at DESC);

CREATE TABLE exchange_connections (
    user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    exchange text NOT NULL CHECK (exchange IN ('BYBIT', 'BINANCE')),
    trading_mode text NOT NULL CHECK (trading_mode IN ('DEMO', 'LIVE')),
    api_key_ciphertext bytea,
    api_secret_ciphertext bytea,
    verified_at timestamptz,
    verification_status text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT exchange_credentials_together CHECK (
        (api_key_ciphertext IS NULL) = (api_secret_ciphertext IS NULL)
    )
);

CREATE TABLE openai_connections (
    user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    base_url text NOT NULL,
    api_key_ciphertext bytea,
    model_id text NOT NULL,
    decision_timeout_sec integer CHECK (decision_timeout_sec > 0),
    max_output_tokens integer CHECK (max_output_tokens > 0),
    reasoning_effort text CHECK (reasoning_effort IN ('low', 'medium', 'high')),
    verified_at timestamptz,
    verification_status text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
