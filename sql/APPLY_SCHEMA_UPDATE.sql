-- ==============================================================
-- RUN THIS IN SUPABASE SQL EDITOR
-- Adds hosting support columns to minecraft_server_projects
-- ==============================================================

-- Add new columns for RAM, hosting, and server config
ALTER TABLE minecraft_server_projects 
ADD COLUMN IF NOT EXISTS ram_gb INTEGER DEFAULT 4,
ADD COLUMN IF NOT EXISTS is_published BOOLEAN DEFAULT false,
ADD COLUMN IF NOT EXISTS published_url TEXT,
ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ,
ADD COLUMN IF NOT EXISTS pvc_name TEXT,
ADD COLUMN IF NOT EXISTS deployment_name TEXT;

-- Verify the changes
SELECT column_name, data_type, column_default 
FROM information_schema.columns 
WHERE table_name = 'minecraft_server_projects'
ORDER BY ordinal_position;
