'use client'

import { useState, useEffect, useCallback } from 'react'
import { createClient } from '@/lib/supabase/client'
import { useRouter } from 'next/navigation'
import Link from 'next/link'

// Supported versions and loaders - matches server.py
const SUPPORTED_VERSIONS: Record<string, { java: number; loaders: string[]; description: string }> = {
  "1.21.11": { java: 21, loaders: ["vanilla", "fabric"], description: "Latest (Dec 2024)" },
  "1.21.4": { java: 21, loaders: ["vanilla", "fabric", "neoforge"], description: "Recent" },
  "1.20.1": { java: 17, loaders: ["vanilla", "fabric", "forge", "neoforge"], description: "Popular modded" },
  "1.19.2": { java: 17, loaders: ["vanilla", "fabric", "forge"], description: "Stable" },
  "1.18.2": { java: 17, loaders: ["vanilla", "fabric", "forge"], description: "Stable" },
  "1.16.5": { java: 8, loaders: ["vanilla", "fabric", "forge"], description: "Classic modded" },
  "1.12.2": { java: 8, loaders: ["vanilla", "forge"], description: "Legacy mods (Thaumcraft, etc)" },
  "1.7.10": { java: 8, loaders: ["vanilla", "forge"], description: "Classic legacy" },
}

const LOADER_INFO: Record<string, { name: string; color: string; description: string }> = {
  vanilla: { name: "Vanilla", color: "bg-neutral-600", description: "No mods, pure Minecraft" },
  fabric: { name: "Fabric", color: "bg-blue-600", description: "Lightweight, modern mods" },
  forge: { name: "Forge", color: "bg-orange-600", description: "Classic modding platform" },
  neoforge: { name: "NeoForge", color: "bg-purple-600", description: "Modern Forge fork" },
}

interface ServerProject {
  id: string
  name: string
  description: string | null
  server_version: string
  mod_loader: string
  max_players: number
  status: 'stopped' | 'starting' | 'running' | 'error'
  server_port: number | null
  created_at: string
  updated_at: string
  last_started_at: string | null
}

export default function ServersPage() {
  const [projects, setProjects] = useState<ServerProject[]>([])
  const [isLoading, setIsLoading] = useState(true)
  const [isCreating, setIsCreating] = useState(false)
  const [showCreateModal, setShowCreateModal] = useState(false)
  const [newServerName, setNewServerName] = useState('')
  const [newServerDescription, setNewServerDescription] = useState('')
  const [selectedVersion, setSelectedVersion] = useState('1.21.11')
  const [selectedLoader, setSelectedLoader] = useState('fabric')
  
  const router = useRouter()
  const supabase = createClient()

  const loadProjects = useCallback(async () => {
    const { data: { user } } = await supabase.auth.getUser()
    if (!user) {
      router.push('/login')
      return
    }

    const { data, error } = await supabase
      .from('minecraft_server_projects')
      .select('*')
      .eq('user_id', user.id)
      .order('updated_at', { ascending: false })

    if (data && !error) {
      setProjects(data)
    }
    setIsLoading(false)
  }, [supabase, router])

  useEffect(() => {
    loadProjects()
  }, [loadProjects])

  const createProject = async () => {
    if (!newServerName.trim()) return
    
    setIsCreating(true)
    
    const { data: { user } } = await supabase.auth.getUser()
    if (!user) return

    const { data, error } = await supabase
      .from('minecraft_server_projects')
      .insert({
        user_id: user.id,
        name: newServerName.trim(),
        description: newServerDescription.trim() || null,
        server_version: selectedVersion,
        mod_loader: selectedLoader,
      })
      .select()
      .single()

    if (data && !error) {
      setProjects(prev => [data, ...prev])
      setShowCreateModal(false)
      setNewServerName('')
      setNewServerDescription('')
      setSelectedVersion('1.21.11')
      setSelectedLoader('fabric')
      // Navigate to the new project
      router.push(`/servers/${data.id}`)
    }
    
    setIsCreating(false)
  }

  const deleteProject = async (projectId: string) => {
    if (!confirm('Are you sure you want to delete this server? This cannot be undone.')) {
      return
    }

    const { error } = await supabase
      .from('minecraft_server_projects')
      .delete()
      .eq('id', projectId)

    if (!error) {
      setProjects(prev => prev.filter(p => p.id !== projectId))
    }
  }

  const getStatusColor = (status: string) => {
    switch (status) {
      case 'running': return 'bg-green-500'
      case 'starting': return 'bg-yellow-500'
      case 'error': return 'bg-red-500'
      default: return 'bg-neutral-500'
    }
  }

  const getStatusText = (status: string) => {
    switch (status) {
      case 'running': return 'Running'
      case 'starting': return 'Starting...'
      case 'error': return 'Error'
      default: return 'Stopped'
    }
  }

  if (isLoading) {
    return (
      <main className="min-h-screen bg-[#0a0a0a]">
        <div className="max-w-6xl mx-auto px-6 py-12">
          <div className="flex items-center justify-center h-64">
            <div className="w-6 h-6 border-2 border-emerald-500 border-t-transparent rounded-full animate-spin" />
          </div>
        </div>
      </main>
    )
  }

  return (
    <main className="min-h-screen bg-[#0a0a0a]">
      {/* Header */}
      <div className="border-b border-neutral-800">
        <div className="max-w-6xl mx-auto px-6 py-4 flex items-center justify-between">
          <div className="flex items-center gap-4">
            <Link href="/dashboard" className="text-neutral-400 hover:text-white transition-colors">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M19 12H5M12 19l-7-7 7-7"/>
              </svg>
            </Link>
            <div>
              <h1 className="text-xl font-semibold text-white">Minecraft Servers</h1>
              <p className="text-sm text-neutral-500">Create and manage dedicated servers with AI assistance</p>
            </div>
          </div>
          <button
            onClick={() => setShowCreateModal(true)}
            className="flex items-center gap-2 px-4 py-2 bg-emerald-600 hover:bg-emerald-500 text-white text-sm font-medium rounded-lg transition-colors"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <line x1="12" y1="5" x2="12" y2="19"/>
              <line x1="5" y1="12" x2="19" y2="12"/>
            </svg>
            New Server
          </button>
        </div>
      </div>

      {/* Content */}
      <div className="max-w-6xl mx-auto px-6 py-8">
        {projects.length === 0 ? (
          <div className="text-center py-16">
            <div className="w-16 h-16 bg-neutral-800 rounded-2xl flex items-center justify-center mx-auto mb-4">
              <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" className="text-neutral-500">
                <rect x="2" y="2" width="20" height="8" rx="2"/>
                <rect x="2" y="14" width="20" height="8" rx="2"/>
                <circle cx="6" cy="6" r="1"/>
                <circle cx="6" cy="18" r="1"/>
              </svg>
            </div>
            <h2 className="text-lg font-medium text-white mb-2">No servers yet</h2>
            <p className="text-neutral-500 mb-6 max-w-md mx-auto">
              Create your first Minecraft server and use AI to configure mods, plugins, and settings.
            </p>
            <button
              onClick={() => setShowCreateModal(true)}
              className="inline-flex items-center gap-2 px-5 py-2.5 bg-emerald-600 hover:bg-emerald-500 text-white text-sm font-medium rounded-lg transition-colors"
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <line x1="12" y1="5" x2="12" y2="19"/>
                <line x1="5" y1="12" x2="19" y2="12"/>
              </svg>
              Create Server
            </button>
          </div>
        ) : (
          <div className="grid gap-4">
            {projects.map(project => (
              <div
                key={project.id}
                className="bg-neutral-900/50 border border-neutral-800 rounded-xl p-5 hover:border-neutral-700 transition-colors group"
              >
                <div className="flex items-start justify-between">
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-3 mb-2">
                      <Link
                        href={`/servers/${project.id}`}
                        className="text-lg font-medium text-white hover:text-emerald-400 transition-colors truncate"
                      >
                        {project.name}
                      </Link>
                      <div className="flex items-center gap-1.5">
                        <div className={`w-2 h-2 rounded-full ${getStatusColor(project.status)}`} />
                        <span className="text-xs text-neutral-500">{getStatusText(project.status)}</span>
                      </div>
                    </div>
                    
                    {project.description && (
                      <p className="text-sm text-neutral-400 mb-3 line-clamp-2">{project.description}</p>
                    )}
                    
                    <div className="flex items-center gap-4 text-xs text-neutral-500">
                      <span className="flex items-center gap-1">
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                          <rect x="3" y="3" width="18" height="18" rx="2"/>
                          <path d="M9 3v18M15 3v18"/>
                        </svg>
                        {project.server_version}
                      </span>
                      <span className="flex items-center gap-1">
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                          <path d="M12 2L2 7l10 5 10-5-10-5z"/>
                          <path d="M2 17l10 5 10-5"/>
                          <path d="M2 12l10 5 10-5"/>
                        </svg>
                        {project.mod_loader}
                      </span>
                      <span className="flex items-center gap-1">
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                          <path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/>
                          <circle cx="9" cy="7" r="4"/>
                          <path d="M23 21v-2a4 4 0 0 0-3-3.87"/>
                          <path d="M16 3.13a4 4 0 0 1 0 7.75"/>
                        </svg>
                        {project.max_players} players
                      </span>
                      {project.server_port && (
                        <span className="flex items-center gap-1">
                          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                            <circle cx="12" cy="12" r="10"/>
                            <line x1="2" y1="12" x2="22" y2="12"/>
                            <path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/>
                          </svg>
                          :{project.server_port}
                        </span>
                      )}
                    </div>
                  </div>
                  
                  <div className="flex items-center gap-2 ml-4">
                    <Link
                      href={`/servers/${project.id}`}
                      className="px-3 py-1.5 bg-emerald-600/10 text-emerald-500 hover:bg-emerald-600/20 text-sm font-medium rounded-lg transition-colors"
                    >
                      Edit
                    </Link>
                    <button
                      onClick={() => deleteProject(project.id)}
                      className="px-3 py-1.5 text-neutral-500 hover:text-red-500 hover:bg-red-500/10 text-sm rounded-lg transition-colors opacity-0 group-hover:opacity-100"
                    >
                      Delete
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Create Modal */}
      {showCreateModal && (
        <div className="fixed inset-0 bg-black/60 backdrop-blur-sm flex items-center justify-center z-50 p-4">
          <div className="bg-neutral-900 border border-neutral-800 rounded-2xl w-full max-w-lg p-6 max-h-[90vh] overflow-y-auto">
            <h2 className="text-lg font-semibold text-white mb-4">Create New Server</h2>
            
            <div className="space-y-5">
              {/* Server Name */}
              <div>
                <label className="block text-sm text-neutral-400 mb-1.5">Server Name</label>
                <input
                  type="text"
                  value={newServerName}
                  onChange={(e) => setNewServerName(e.target.value)}
                  placeholder="My Minecraft Server"
                  className="w-full bg-neutral-800 border border-neutral-700 rounded-lg px-4 py-2.5 text-white placeholder-neutral-500 focus:outline-none focus:border-emerald-500 transition-colors"
                  autoFocus
                />
              </div>
              
              {/* Description */}
              <div>
                <label className="block text-sm text-neutral-400 mb-1.5">Description (optional)</label>
                <textarea
                  value={newServerDescription}
                  onChange={(e) => setNewServerDescription(e.target.value)}
                  placeholder="What's this server for?"
                  rows={2}
                  className="w-full bg-neutral-800 border border-neutral-700 rounded-lg px-4 py-2.5 text-white placeholder-neutral-500 focus:outline-none focus:border-emerald-500 transition-colors resize-none"
                />
              </div>

              {/* Minecraft Version */}
              <div>
                <label className="block text-sm text-neutral-400 mb-2">Minecraft Version</label>
                <div className="grid grid-cols-2 gap-2">
                  {Object.entries(SUPPORTED_VERSIONS).map(([version, info]) => (
                    <button
                      key={version}
                      onClick={() => {
                        setSelectedVersion(version)
                        // Auto-select first available loader for this version
                        if (!info.loaders.includes(selectedLoader)) {
                          setSelectedLoader(info.loaders[0])
                        }
                      }}
                      className={`p-3 rounded-lg border text-left transition-all ${
                        selectedVersion === version
                          ? 'bg-emerald-600/20 border-emerald-500 text-white'
                          : 'bg-neutral-800/50 border-neutral-700 text-neutral-300 hover:border-neutral-600'
                      }`}
                    >
                      <div className="font-medium">{version}</div>
                      <div className="text-xs text-neutral-500 mt-0.5">{info.description}</div>
                    </button>
                  ))}
                </div>
              </div>

              {/* Mod Loader */}
              <div>
                <label className="block text-sm text-neutral-400 mb-2">Mod Loader</label>
                <div className="flex flex-wrap gap-2">
                  {SUPPORTED_VERSIONS[selectedVersion]?.loaders.map((loader) => {
                    const info = LOADER_INFO[loader]
                    return (
                      <button
                        key={loader}
                        onClick={() => setSelectedLoader(loader)}
                        className={`px-4 py-2 rounded-lg border transition-all flex items-center gap-2 ${
                          selectedLoader === loader
                            ? 'bg-emerald-600/20 border-emerald-500 text-white'
                            : 'bg-neutral-800/50 border-neutral-700 text-neutral-300 hover:border-neutral-600'
                        }`}
                      >
                        <div className={`w-2 h-2 rounded-full ${info.color}`} />
                        <span className="font-medium">{info.name}</span>
                      </button>
                    )
                  })}
                </div>
                <p className="text-xs text-neutral-500 mt-2">
                  {LOADER_INFO[selectedLoader]?.description}
                </p>
              </div>

              {/* Info Box */}
              <div className="bg-neutral-800/50 border border-neutral-700 rounded-lg p-3">
                <div className="flex items-start gap-2">
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="text-emerald-500 mt-0.5 flex-shrink-0">
                    <circle cx="12" cy="12" r="10"/>
                    <path d="M12 16v-4M12 8h.01"/>
                  </svg>
                  <div className="text-xs text-neutral-400">
                    <strong className="text-neutral-300">Tip:</strong> Choose your version carefully! 
                    For classic mods like Thaumcraft, select <strong>1.12.2 + Forge</strong>. 
                    For modern performance mods, use <strong>1.21.11 + Fabric</strong>.
                  </div>
                </div>
              </div>
            </div>
            
            <div className="flex items-center gap-3 mt-6">
              <button
                onClick={() => setShowCreateModal(false)}
                className="flex-1 px-4 py-2.5 text-neutral-400 hover:text-white border border-neutral-700 hover:border-neutral-600 rounded-lg text-sm font-medium transition-colors"
              >
                Cancel
              </button>
              <button
                onClick={createProject}
                disabled={!newServerName.trim() || isCreating}
                className="flex-1 px-4 py-2.5 bg-emerald-600 hover:bg-emerald-500 disabled:bg-neutral-700 disabled:text-neutral-500 text-white rounded-lg text-sm font-medium transition-colors flex items-center justify-center gap-2"
              >
                {isCreating ? (
                  <>
                    <div className="w-4 h-4 border-2 border-white/30 border-t-white rounded-full animate-spin" />
                    Creating...
                  </>
                ) : (
                  'Create Server'
                )}
              </button>
            </div>
          </div>
        </div>
      )}
    </main>
  )
}

