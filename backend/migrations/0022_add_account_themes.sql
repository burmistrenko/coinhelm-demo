ALTER TABLE exchange_connections DROP CONSTRAINT exchange_connections_theme_check;
ALTER TABLE exchange_connections ADD CONSTRAINT exchange_connections_theme_check
    CHECK (theme IN ('crypto-man', 'crypto-girl', 'tokyo-night', 'quiet-luxury'));

ALTER TABLE user_preferences DROP CONSTRAINT user_preferences_theme_check;
ALTER TABLE user_preferences ADD CONSTRAINT user_preferences_theme_check
    CHECK (theme IN ('crypto-man', 'crypto-girl', 'tokyo-night', 'quiet-luxury'));
