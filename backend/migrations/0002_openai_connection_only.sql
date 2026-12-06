DO $$
BEGIN
    IF to_regclass('public.ai_connections') IS NOT NULL THEN
        CREATE TABLE IF NOT EXISTS openai_connections (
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

        INSERT INTO openai_connections (
            user_id, base_url, api_key_ciphertext, model_id,
            decision_timeout_sec, max_output_tokens, reasoning_effort,
            verified_at, verification_status, created_at, updated_at
        )
        SELECT
            user_id, base_url, api_key_ciphertext, model_id,
            decision_timeout_sec, max_output_tokens, reasoning_effort,
            verified_at, verification_status, created_at, updated_at
        FROM ai_connections
        WHERE provider = 'OPENAI'
        ON CONFLICT (user_id) DO UPDATE SET
            base_url = EXCLUDED.base_url,
            api_key_ciphertext = EXCLUDED.api_key_ciphertext,
            model_id = EXCLUDED.model_id,
            decision_timeout_sec = EXCLUDED.decision_timeout_sec,
            max_output_tokens = EXCLUDED.max_output_tokens,
            reasoning_effort = EXCLUDED.reasoning_effort,
            verified_at = EXCLUDED.verified_at,
            verification_status = EXCLUDED.verification_status,
            updated_at = EXCLUDED.updated_at;

        DROP TABLE ai_connections;
    END IF;
END $$;
