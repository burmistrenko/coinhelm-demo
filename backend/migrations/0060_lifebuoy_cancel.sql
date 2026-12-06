-- Separate explicit pair cancellation from the historical stop-BUY request.
ALTER TABLE grid_lifebuoys ADD COLUMN cancel_requested boolean NOT NULL DEFAULT false;
