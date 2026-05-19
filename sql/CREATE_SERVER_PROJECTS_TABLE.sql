-- ==============================================================
-- RUN THIS IN SUPABASE SQL EDITOR
-- Creates the minecraft_server_projects table for server hosting
-- Go to: https://supabase.com/dashboard/project/ximaifnuynbswxtnpiid/sql/new
-- ==============================================================

-- Create the minecraft_server_projects table
CREATE TABLE IF NOT EXISTS minecraft_server_projects (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  description TEXT,
  server_version TEXT NOT NULL DEFAULT '1.21.1',
  mod_loader TEXT NOT NULL DEFAULT 'fabric',
  max_players INTEGER DEFAULT 20,
  status TEXT NOT NULL DEFAULT 'stopped' CHECK (status IN ('stopped', 'starting', 'running', 'stopping', 'error')),
  server_port INTEGER,
  vm_host TEXT,
  ram_gb INTEGER DEFAULT 4,
  project_type TEXT DEFAULT 'server_only',
  is_published BOOLEAN DEFAULT false,
  published_url TEXT,
  published_at TIMESTAMPTZ,
  pvc_name TEXT,
  deployment_name TEXT,
  created_at TIMESTAMPTZ DEFAULT now(),
  updated_at TIMESTAMPTZ DEFAULT now()
);

-- Create indexes
CREATE INDEX IF NOT EXISTS idx_minecraft_server_projects_user_id ON minecraft_server_projects(user_id);
CREATE INDEX IF NOT EXISTS idx_minecraft_server_projects_status ON minecraft_server_projects(status);

-- Enable RLS
ALTER TABLE minecraft_server_projects ENABLE ROW LEVEL SECURITY;

-- RLS Policies
DROP POLICY IF EXISTS "Users can view own server projects" ON minecraft_server_projects;
CREATE POLICY "Users can view own server projects" ON minecraft_server_projects
  FOR SELECT USING (auth.uid() = user_id);

DROP POLICY IF EXISTS "Users can insert own server projects" ON minecraft_server_projects;
CREATE POLICY "Users can insert own server projects" ON minecraft_server_projects
  FOR INSERT WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS "Users can update own server projects" ON minecraft_server_projects;
CREATE POLICY "Users can update own server projects" ON minecraft_server_projects
  FOR UPDATE USING (auth.uid() = user_id);

DROP POLICY IF EXISTS "Users can delete own server projects" ON minecraft_server_projects;
CREATE POLICY "Users can delete own server projects" ON minecraft_server_projects
  FOR DELETE USING (auth.uid() = user_id);

-- Trigger for updated_at
DROP TRIGGER IF EXISTS update_minecraft_server_projects_updated_at ON minecraft_server_projects;
CREATE TRIGGER update_minecraft_server_projects_updated_at
  BEFORE UPDATE ON minecraft_server_projects
  FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

-- Verify the table was created
SELECT column_name, data_type, column_default 
FROM information_schema.columns 
WHERE table_name = 'minecraft_server_projects'
ORDER BY ordinal_position;
