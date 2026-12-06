-- Preserve ambiguous manual additions across navigation and worker restarts.
ALTER TABLE grid_commands ADD COLUMN margin_transfer_state text
 CHECK (margin_transfer_state IN ('SUBMITTING','ACCEPTED','REJECTED','UNCERTAIN'));
