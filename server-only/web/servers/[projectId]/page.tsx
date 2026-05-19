'use client'

import { useState, useEffect, useRef, useCallback } from 'react'
import { createClient } from '@/lib/supabase/client'
import { useRouter } from 'next/navigation'
import Link from 'next/link'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

// Server API configuration - update this to your VM host
const SERVER_API_HOST = process.env.NEXT_PUBLIC_SERVER_API_HOST || '136.115.7.77:5000'
const SERVER_VM_IP = '136.115.7.77' // External IP for Minecraft connections

interface MessageEvent {
  type: 'text' | 'tool'
  content: string
}

interface Message {
  id?: string
  role: 'user' | 'assistant'
  content: string
  events?: MessageEvent[]
  message_index?: number
}

interface Conversation {
  id: string
  name: string
  claude_session_id?: string
  created_at: string
  updated_at: string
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
  vm_host: string | null
}

interface StreamEvent {
  type: 'text' | 'tool' | 'thinking'
  content: string
}

export default function ServerEditPage({ params }: { params: Promise<{ projectId: string }> }) {
  const [projectId, setProjectId] = useState<string | null>(null)
  const [project, setProject] = useState<ServerProject | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  
  // Conversation state
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [currentConversation, setCurrentConversation] = useState<Conversation | null>(null)
  const [messages, setMessages] = useState<Message[]>([])
  const [streamEvents, setStreamEvents] = useState<StreamEvent[]>([])
  const [showHistory, setShowHistory] = useState(false)
  
  const [input, setInput] = useState('')
  const [isSending, setIsSending] = useState(false)
  const [serverLogs, setServerLogs] = useState<string>('')
  const [showLogs, setShowLogs] = useState(false)
  
  // File browser state
  const [showFileBrowser, setShowFileBrowser] = useState(false)
  const [fileBrowserPath, setFileBrowserPath] = useState('')
  const [fileBrowserItems, setFileBrowserItems] = useState<Array<{
    name: string
    type: 'file' | 'folder'
    size: number | null
    modified: string
  }>>([])
  const [fileBrowserLoading, setFileBrowserLoading] = useState(false)
  const [selectedFile, setSelectedFile] = useState<{
    path: string
    content: string
    size: number
    binary: boolean
  } | null>(null)
  
  const messagesEndRef = useRef<HTMLDivElement>(null)
  const messagesRef = useRef<Message[]>([])
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const router = useRouter()
  const supabase = createClient()

  // Auto-resize textarea
  const handleInputChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    setInput(e.target.value)
    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto'
      textareaRef.current.style.height = Math.min(textareaRef.current.scrollHeight, 150) + 'px'
    }
  }

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      if (input.trim() && !isSending) {
        sendMessage(e as unknown as React.FormEvent)
      }
    }
  }

  useEffect(() => {
    messagesRef.current = messages
  }, [messages])

  useEffect(() => {
    params.then((p) => setProjectId(p.projectId))
  }, [params])

  // Load project
  useEffect(() => {
    if (!projectId) return

    async function loadProject() {
      const { data: { user } } = await supabase.auth.getUser()
      if (!user) {
        router.push('/login')
        return
      }

      const { data, error } = await supabase
        .from('minecraft_server_projects')
        .select('*')
        .eq('id', projectId)
        .eq('user_id', user.id)
        .single()

      if (error || !data) {
        setError('Project not found')
        setIsLoading(false)
        return
      }

      setProject(data)
      setIsLoading(false)
      loadConversations()
    }

    loadProject()
  }, [projectId, router, supabase])

  // Sync server status from API
  const syncServerStatus = async (userId: string, projId: string) => {
    try {
      console.log('[SYNC] Fetching status for', projId)
      const res = await fetch(`http://${SERVER_API_HOST}/api/server/status`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: userId, project_id: projId }),
      })
      const data = await res.json()
      console.log('[SYNC] Got response:', data)
      
      if (data.success) {
        // Use minecraft_running for actual game server status, container.status for container
        const isRunning = data.status === 'running' && data.minecraft_running
        const newStatus = isRunning ? 'running' : (data.status === 'running' ? 'starting' : 'stopped')
        
        console.log('[SYNC] Updating state - status:', newStatus, 'port:', data.port)
        
        // Update local state with REAL data from container
        setProject(prev => prev ? { 
          ...prev, 
          status: newStatus,
          server_port: data.port || null,
          server_version: data.server_version || prev.server_version,
          mod_loader: data.mod_loader || prev.mod_loader,
          max_players: data.max_players || prev.max_players
        } : null)
        
        // Update Supabase with real data
        await supabase.from('minecraft_server_projects').update({ 
          status: newStatus,
          server_port: data.port || null,
          server_version: data.server_version,
          mod_loader: data.mod_loader,
          max_players: data.max_players
        }).eq('id', projId)
      } else if (data.status === 'not_found') {
        console.log('[SYNC] Container not found')
        // Container doesn't exist yet
        setProject(prev => prev ? { ...prev, status: 'stopped', server_port: null } : null)
        await supabase.from('minecraft_server_projects').update({ 
          status: 'stopped',
          server_port: null
        }).eq('id', projId)
      }
    } catch (e) {
      console.error('[SYNC] Failed to sync server status:', e)
    }
  }

  // Poll server status every 5 seconds
  useEffect(() => {
    if (!projectId) return
    
    const pollStatus = async () => {
      const { data: { user } } = await supabase.auth.getUser()
      if (user) {
        console.log('[POLL] Running poll for', projectId)
        await syncServerStatus(user.id, projectId)
      }
    }
    
    // Initial sync immediately
    pollStatus()
    
    // Poll every 5 seconds
    const interval = setInterval(pollStatus, 5000)
    
    return () => clearInterval(interval)
  }, [projectId, supabase])

  // Load conversations
  const loadConversations = useCallback(async () => {
    if (!projectId) return
    
    const { data: { user } } = await supabase.auth.getUser()
    if (!user) return
    
    const { data } = await supabase
      .from('minecraft_server_conversations')
      .select('*')
      .eq('user_id', user.id)
      .eq('project_id', projectId)
      .order('updated_at', { ascending: false })
    
    if (data) {
      setConversations(data)
      if (data.length > 0 && !currentConversation) {
        selectConversation(data[0])
      }
    }
  }, [projectId, supabase, currentConversation])

  // Load messages
  const loadMessages = useCallback(async (conversationId: string) => {
    const { data } = await supabase
      .from('minecraft_server_messages')
      .select('*')
      .eq('conversation_id', conversationId)
      .order('message_index', { ascending: true })
    
    if (data) {
      const formattedMessages: Message[] = data.map(m => ({
        id: m.id,
        role: m.role as 'user' | 'assistant',
        content: m.content,
        events: m.events || [],
        message_index: m.message_index
      }))
      setMessages(formattedMessages)
      messagesRef.current = formattedMessages
    }
  }, [supabase])

  const selectConversation = useCallback(async (conv: Conversation) => {
    setCurrentConversation(conv)
    await loadMessages(conv.id)
    setShowHistory(false)
  }, [loadMessages])

  const createNewConversation = useCallback(async () => {
    const { data: { user } } = await supabase.auth.getUser()
    if (!user || !projectId) return
    
    const { data, error } = await supabase
      .from('minecraft_server_conversations')
      .insert({
        user_id: user.id,
        project_id: projectId,
        name: `Chat ${conversations.length + 1}`
      })
      .select()
      .single()
    
    if (data && !error) {
      setConversations(prev => [data, ...prev])
      setCurrentConversation(data)
      setMessages([])
      messagesRef.current = []
      setShowHistory(false)
    }
  }, [supabase, projectId, conversations.length])

  // Scroll to bottom
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, streamEvents])

  // Save message
  const saveMessage = async (conversationId: string, role: 'user' | 'assistant', content: string, events: MessageEvent[], messageIndex: number) => {
    await supabase
      .from('minecraft_server_messages')
      .insert({
        conversation_id: conversationId,
        role,
        content,
        events,
        message_index: messageIndex
      })
  }

  // Send message to Claude Code
  async function sendMessage(e: React.FormEvent) {
    e.preventDefault()
    if (!input.trim() || isSending || !project) return

    if (!currentConversation) {
      await createNewConversation()
      return
    }

    const userMessage = input.trim()
    setInput('')
    
    const messageIndex = messages.length
    
    const userMsg: Message = { 
      role: 'user', 
      content: userMessage,
      message_index: messageIndex
    }
    const newMessages = [...messagesRef.current, userMsg]
    messagesRef.current = newMessages
    setMessages(newMessages)
    
    await saveMessage(currentConversation.id, 'user', userMessage, [], messageIndex)
    
    setIsSending(true)
    setStreamEvents([{ type: 'thinking', content: 'thinking...' }])

    let eventLog: MessageEvent[] = []
    const { data: { user } } = await supabase.auth.getUser()

    try {
      const res = await fetch(`http://${SERVER_API_HOST}/api/chat/stream`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ 
          message: userMessage,
          user_id: user?.id,
          project_id: projectId,
          conversation_id: currentConversation.id
        }),
      })

      if (!res.ok) throw new Error('Stream request failed')

      const reader = res.body?.getReader()
      const decoder = new TextDecoder()
      if (!reader) throw new Error('No reader available')

      let buffer = ''

      while (true) {
        const { done, value } = await reader.read()
        if (done) break

        buffer += decoder.decode(value, { stream: true })
        
        const parts = buffer.split('\n\n')
        buffer = parts.pop() || ''

        let hasNewEvents = false
        for (const part of parts) {
          for (const line of part.split('\n')) {
            if (line.startsWith('data: ')) {
              try {
                const data = JSON.parse(line.slice(6))
                
                if (data.type === 'text' && data.content) {
                  eventLog = [...eventLog, { type: 'text', content: data.content }]
                  hasNewEvents = true
                  
                  // Detect rebuild operation in progress
                  if (data.content.includes('/api/server/rebuild') || 
                      data.content.includes('rebuilding') ||
                      data.content.includes('Rebuild to')) {
                    setProject(prev => prev ? { ...prev, status: 'starting' } : null)
                  }
                } else if (data.type === 'tool' && data.name) {
                  eventLog = [...eventLog, { type: 'tool', content: data.name }]
                  hasNewEvents = true
                } else if (data.type === 'done' && data.result) {
                  if (eventLog.filter(e => e.type === 'text').length === 0) {
                    eventLog = [...eventLog, { type: 'text', content: data.result }]
                    hasNewEvents = true
                  }
                }
              } catch { /* ignore */ }
            }
          }
        }

        if (hasNewEvents) {
          setStreamEvents(eventLog)
        }
      }
      
      setStreamEvents([])
      
      const textParts = eventLog.filter(e => e.type === 'text').map(e => e.content)
      const finalContent = textParts.join('\n\n')
      
      if (eventLog.length > 0) {
        const assistantMsg: Message = { 
          role: 'assistant', 
          content: finalContent,
          events: eventLog,
          message_index: messageIndex + 1
        }
        const updatedMessages = [...messagesRef.current, assistantMsg]
        messagesRef.current = updatedMessages
        setMessages(updatedMessages)
        
        await saveMessage(currentConversation.id, 'assistant', finalContent, eventLog, messageIndex + 1)
      }
    } catch (err) {
      setStreamEvents([])
      
      // Save whatever partial response we got before the error
      const textParts = eventLog.filter(e => e.type === 'text').map(e => e.content)
      const partialContent = textParts.join('\n\n')
      
      if (partialContent.length > 0) {
        // We have some content - save it as a partial response
        const assistantMsg: Message = { 
          role: 'assistant', 
          content: partialContent + '\n\n*[Response interrupted - connection lost]*',
          events: eventLog,
          message_index: messageIndex + 1
        }
        const updatedMessages = [...messagesRef.current, assistantMsg]
        messagesRef.current = updatedMessages
        setMessages(updatedMessages)
        await saveMessage(currentConversation.id, 'assistant', assistantMsg.content, eventLog, messageIndex + 1)
      } else {
        // No content received at all
        const errorMsg: Message = { role: 'assistant', content: 'Failed to connect to server. Please try again.', message_index: messageIndex + 1 }
        const updatedMessages = [...messagesRef.current, errorMsg]
        messagesRef.current = updatedMessages
        setMessages(updatedMessages)
        // Save error message so it persists
        await saveMessage(currentConversation.id, 'assistant', errorMsg.content, [], messageIndex + 1)
      }
    } finally {
      setIsSending(false)
    }
  }

  // Server control functions
  async function startServer() {
    if (!project || !projectId) return
    const { data: { user } } = await supabase.auth.getUser()
    if (!user) return
    
    await supabase.from('minecraft_server_projects').update({ status: 'starting' }).eq('id', project.id)
    setProject(prev => prev ? { ...prev, status: 'starting' } : null)

    try {
      const res = await fetch(`http://${SERVER_API_HOST}/api/server/create`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: user.id, project_id: projectId }),
      })
      const data = await res.json()
      
      if (data.success) {
        await supabase.from('minecraft_server_projects').update({ 
          status: 'running',
          server_port: data.port,
          vm_host: SERVER_VM_IP
        }).eq('id', project.id)
        setProject(prev => prev ? { ...prev, status: 'running', server_port: data.port } : null)
      } else {
        // Server might already exist, sync status
        await syncServerStatus(user.id, projectId)
      }
    } catch {
      await supabase.from('minecraft_server_projects').update({ status: 'error' }).eq('id', project.id)
      setProject(prev => prev ? { ...prev, status: 'error' } : null)
    }
  }

  async function stopServer() {
    if (!project) return
    const { data: { user } } = await supabase.auth.getUser()

    try {
      await fetch(`http://${SERVER_API_HOST}/api/server/stop`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: user?.id, project_id: projectId }),
      })
      
      await supabase.from('minecraft_server_projects').update({ status: 'stopped' }).eq('id', project.id)
      setProject(prev => prev ? { ...prev, status: 'stopped' } : null)
    } catch {
      // ignore
    }
  }

  async function fetchLogs() {
    if (!project) return
    const { data: { user } } = await supabase.auth.getUser()

    try {
      const res = await fetch(`http://${SERVER_API_HOST}/api/server/logs`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: user?.id, project_id: projectId, tail: 100 }),
      })
      const data = await res.json()
      if (data.success) {
        setServerLogs(data.logs)
      }
    } catch {
      setServerLogs('Failed to fetch logs')
    }
  }

  // File browser functions
  const loadFileBrowser = async (path: string = '') => {
    if (!projectId) return
    const { data: { user } } = await supabase.auth.getUser()
    if (!user) return
    
    setFileBrowserLoading(true)
    setSelectedFile(null)
    
    try {
      const res = await fetch(`http://${SERVER_API_HOST}/api/files/list`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: user.id, project_id: projectId, path }),
      })
      
      if (res.ok) {
        const data = await res.json()
        if (data.success) {
          setFileBrowserPath(path)
          setFileBrowserItems(data.items)
        }
      }
    } catch (err) {
      console.error('[FileBrowser] Error loading:', err)
    } finally {
      setFileBrowserLoading(false)
    }
  }

  const openFile = async (filePath: string) => {
    if (!projectId) return
    const { data: { user } } = await supabase.auth.getUser()
    if (!user) return
    
    setFileBrowserLoading(true)
    
    try {
      const res = await fetch(`http://${SERVER_API_HOST}/api/files/read`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: user.id, project_id: projectId, path: filePath }),
      })
      
      if (res.ok) {
        const data = await res.json()
        if (data.success) {
          setSelectedFile({
            path: filePath,
            content: data.content,
            size: data.size,
            binary: data.binary || false,
          })
        }
      }
    } catch (err) {
      console.error('[FileBrowser] Error reading file:', err)
    } finally {
      setFileBrowserLoading(false)
    }
  }

  const navigateUp = () => {
    if (!fileBrowserPath) return
    const parts = fileBrowserPath.split('/').filter(Boolean)
    parts.pop()
    loadFileBrowser(parts.join('/'))
  }

  const formatFileSize = (bytes: number | null) => {
    if (bytes === null) return '-'
    if (bytes < 1024) return `${bytes} B`
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  }

  const getDownloadUrl = async (path: string) => {
    const { data: { user } } = await supabase.auth.getUser()
    if (!user) return ''
    return `http://${SERVER_API_HOST}/api/files/download?user_id=${user.id}&project_id=${projectId}&path=${encodeURIComponent(path)}`
  }

  const getDownloadAllUrl = async () => {
    const { data: { user } } = await supabase.auth.getUser()
    if (!user) return ''
    return `http://${SERVER_API_HOST}/api/files/download-all?user_id=${user.id}&project_id=${projectId}`
  }

  if (isLoading) {
    return (
      <main className="min-h-screen bg-[#0a0a0a] flex items-center justify-center">
        <div className="w-6 h-6 border-2 border-emerald-500 border-t-transparent rounded-full animate-spin" />
      </main>
    )
  }

  if (error || !project) {
    return (
      <main className="min-h-screen bg-[#0a0a0a] flex items-center justify-center">
        <div className="text-center">
          <p className="text-red-500 mb-4">{error || 'Project not found'}</p>
          <Link href="/servers" className="text-emerald-500 hover:underline">Back to servers</Link>
        </div>
      </main>
    )
  }

  return (
    <main className="h-screen bg-[#0a0a0a] flex flex-col">
      {/* Header */}
      <div className="border-b border-neutral-800 px-4 py-3 flex items-center justify-between shrink-0">
        <div className="flex items-center gap-4">
          <Link href="/servers" className="text-neutral-400 hover:text-white transition-colors">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M19 12H5M12 19l-7-7 7-7"/>
            </svg>
          </Link>
          <div>
            <h1 className="text-lg font-semibold text-white">{project.name}</h1>
            <div className="flex items-center gap-3 text-xs text-neutral-500">
              <span>{project.server_version} • {project.mod_loader}</span>
              {project.server_port && <span>Port: {project.server_port}</span>}
            </div>
          </div>
        </div>
        
        <div className="flex items-center gap-3">
          {/* Server Status */}
          <div className="flex items-center gap-2">
            <div className={`w-2 h-2 rounded-full ${
              project.status === 'running' ? 'bg-green-500' :
              project.status === 'starting' ? 'bg-yellow-500 animate-pulse' :
              project.status === 'error' ? 'bg-red-500' : 'bg-neutral-500'
            }`} />
            <span className="text-sm text-neutral-400 capitalize">{project.status}</span>
          </div>
          
          {/* Server Controls */}
          {project.status === 'stopped' || project.status === 'error' ? (
            <button
              onClick={startServer}
              className="px-3 py-1.5 bg-emerald-600 hover:bg-emerald-500 text-white text-sm rounded-lg transition-colors"
            >
              Start Server
            </button>
          ) : project.status === 'running' ? (
            <button
              onClick={stopServer}
              className="px-3 py-1.5 bg-red-600/20 text-red-500 hover:bg-red-600/30 text-sm rounded-lg transition-colors"
            >
              Stop
            </button>
          ) : null}
          
          {/* Logs Button */}
          <button
            onClick={() => { setShowLogs(!showLogs); if (!showLogs) fetchLogs(); }}
            className="px-3 py-1.5 text-neutral-400 hover:text-white text-sm transition-colors"
          >
            Logs
          </button>
          
          {/* Files Button */}
          <button
            onClick={() => { setShowFileBrowser(true); loadFileBrowser(''); }}
            className="px-3 py-1.5 text-neutral-400 hover:text-white text-sm transition-colors"
            title="Browse server files"
          >
            Files
          </button>
        </div>
      </div>

      {/* Main Content */}
      <div className="flex-1 flex overflow-hidden">
        {/* Chat Panel */}
        <div className="w-[420px] bg-[#0a0a0a] flex flex-col border-r border-neutral-800 shrink-0">
          {/* Chat Header */}
          <div className="border-b border-neutral-800 px-4 py-3 flex items-center justify-between">
            <button
              onClick={() => setShowHistory(!showHistory)}
              className="flex items-center gap-2 px-3 py-1.5 rounded-lg bg-neutral-900 border border-neutral-800 text-neutral-300 hover:border-neutral-700 transition-colors"
            >
              <span className="text-sm truncate max-w-[140px]">{currentConversation?.name || 'New Chat'}</span>
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <polyline points="6,9 12,15 18,9"/>
              </svg>
            </button>
            <button
              onClick={createNewConversation}
              className="px-3 py-1.5 rounded-lg bg-neutral-900 border border-neutral-800 text-neutral-300 hover:border-neutral-700 text-sm transition-colors"
            >
              + New
            </button>
          </div>

          {/* History Dropdown */}
          {showHistory && (
            <div className="absolute top-[120px] left-4 bg-neutral-900 border border-neutral-700 rounded-lg shadow-xl z-50 w-60 max-h-60 overflow-y-auto">
              {conversations.map(conv => (
                <button
                  key={conv.id}
                  onClick={() => selectConversation(conv)}
                  className={`w-full text-left px-4 py-2.5 text-sm transition-colors ${
                    currentConversation?.id === conv.id 
                      ? 'bg-neutral-800 text-white' 
                      : 'text-neutral-400 hover:bg-neutral-800 hover:text-white'
                  }`}
                >
                  {conv.name}
                </button>
              ))}
            </div>
          )}

          {/* Messages */}
          <div className="flex-1 overflow-y-auto p-4 space-y-3">
            {messages.length === 0 && !isSending && (
              <div className="text-neutral-500 text-sm">
                Ask Claude to help configure your Minecraft server. Try:
                <ul className="mt-2 space-y-1 text-neutral-600">
                  <li>• "Add Lithium mod for better performance"</li>
                  <li>• "Set difficulty to hard"</li>
                  <li>• "Add me as an operator"</li>
                </ul>
              </div>
            )}
            
            {messages.map((msg, i) => (
              <div key={i} className="space-y-1">
                {msg.role === 'user' ? (
                  <div className="inline-block bg-neutral-800 text-white text-sm px-4 py-2.5 rounded-xl">
                    {msg.content}
                  </div>
                ) : (
                  <div className="pl-1 space-y-1 prose prose-sm prose-invert max-w-none prose-pre:bg-neutral-800 prose-pre:rounded-lg prose-code:text-emerald-400 text-sm">
                    {msg.events ? (
                      msg.events.map((event, j) => (
                        <div key={j}>
                          {event.type === 'tool' ? (
                            <div className="text-neutral-500 text-xs italic">{event.content}</div>
                          ) : (
                            <ReactMarkdown remarkPlugins={[remarkGfm]}>{event.content}</ReactMarkdown>
                          )}
                        </div>
                      ))
                    ) : (
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>{msg.content}</ReactMarkdown>
                    )}
                  </div>
                )}
              </div>
            ))}

            {isSending && streamEvents.length > 0 && (
              <div className="pl-1 space-y-1 prose prose-sm prose-invert max-w-none">
                {streamEvents.map((event, i) => (
                  <div key={i}>
                    {event.type === 'thinking' && (
                      <span className="text-neutral-500 text-xs italic">{event.content}</span>
                    )}
                    {event.type === 'tool' && (
                      <div className="text-neutral-500 text-xs italic">{event.content}</div>
                    )}
                    {event.type === 'text' && (
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>{event.content}</ReactMarkdown>
                    )}
                  </div>
                ))}
              </div>
            )}

            <div ref={messagesEndRef} />
          </div>

          {/* Input */}
          <form onSubmit={sendMessage} className="p-4 border-t border-neutral-800">
            <div className="relative">
              <textarea
                ref={textareaRef}
                value={input}
                onChange={handleInputChange}
                onKeyDown={handleKeyDown}
                placeholder="Ask Claude to configure your server..."
                rows={1}
                className="w-full bg-neutral-900 border border-neutral-800 rounded-xl px-4 py-3 pr-12 text-white text-sm placeholder-neutral-600 focus:outline-none focus:border-emerald-600 resize-none"
                style={{ minHeight: '44px', maxHeight: '150px' }}
                disabled={isSending}
              />
              <button
                type="submit"
                disabled={isSending || !input.trim()}
                className="absolute right-2 bottom-2 w-8 h-8 rounded-full bg-emerald-600 text-white flex items-center justify-center disabled:bg-neutral-700 disabled:text-neutral-500 transition-colors hover:bg-emerald-500"
              >
                {isSending ? (
                  <div className="w-4 h-4 border-2 border-neutral-500 border-t-transparent rounded-full animate-spin" />
                ) : (
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                    <line x1="5" y1="12" x2="19" y2="12"/>
                    <polyline points="12,5 19,12 12,19"/>
                  </svg>
                )}
              </button>
            </div>
          </form>
        </div>

        {/* Server Info Panel */}
        <div className="flex-1 p-6 overflow-y-auto">
          {showLogs ? (
            <div className="h-full flex flex-col">
              <div className="flex items-center justify-between mb-4">
                <h2 className="text-lg font-semibold text-white">Server Logs</h2>
                <button onClick={() => fetchLogs()} className="text-sm text-neutral-400 hover:text-white">
                  Refresh
                </button>
              </div>
              <pre className="flex-1 bg-neutral-900 rounded-lg p-4 text-xs text-neutral-300 overflow-auto font-mono">
                {serverLogs || 'No logs available'}
              </pre>
            </div>
          ) : (
            <div className="space-y-6">
              <div>
                <h2 className="text-lg font-semibold text-white mb-4">Server Configuration</h2>
                <div className="grid grid-cols-2 gap-4">
                  <div className="bg-neutral-900/50 border border-neutral-800 rounded-xl p-4">
                    <div className="text-neutral-500 text-xs uppercase tracking-wide mb-1">Version</div>
                    <div className="text-white font-medium">{project.server_version}</div>
                  </div>
                  <div className="bg-neutral-900/50 border border-neutral-800 rounded-xl p-4">
                    <div className="text-neutral-500 text-xs uppercase tracking-wide mb-1">Mod Loader</div>
                    <div className="text-white font-medium capitalize">{project.mod_loader}</div>
                  </div>
                  <div className="bg-neutral-900/50 border border-neutral-800 rounded-xl p-4">
                    <div className="text-neutral-500 text-xs uppercase tracking-wide mb-1">Max Players</div>
                    <div className="text-white font-medium">{project.max_players}</div>
                  </div>
                  <div className="bg-neutral-900/50 border border-neutral-800 rounded-xl p-4">
                    <div className="text-neutral-500 text-xs uppercase tracking-wide mb-1">Port</div>
                    <div className="text-white font-medium">{project.server_port || 'Not assigned'}</div>
                  </div>
                </div>
              </div>

              <div>
                <h3 className="text-md font-semibold text-white mb-3">Quick Actions</h3>
                <div className="space-y-2">
                  <button
                    onClick={() => setInput('Show me the current server.properties configuration')}
                    className="w-full text-left px-4 py-3 bg-neutral-900/50 border border-neutral-800 rounded-lg text-sm text-neutral-300 hover:border-neutral-700 transition-colors"
                  >
                    📋 View server.properties
                  </button>
                  <button
                    onClick={() => setInput('List all installed mods in the mods folder')}
                    className="w-full text-left px-4 py-3 bg-neutral-900/50 border border-neutral-800 rounded-lg text-sm text-neutral-300 hover:border-neutral-700 transition-colors"
                  >
                    📦 List installed mods
                  </button>
                  <button
                    onClick={() => setInput('Help me add a popular performance mod like Lithium')}
                    className="w-full text-left px-4 py-3 bg-neutral-900/50 border border-neutral-800 rounded-lg text-sm text-neutral-300 hover:border-neutral-700 transition-colors"
                  >
                    ⚡ Add performance mods
                  </button>
                  <button
                    onClick={() => setInput('Create a custom datapack that doubles ore drops')}
                    className="w-full text-left px-4 py-3 bg-neutral-900/50 border border-neutral-800 rounded-lg text-sm text-neutral-300 hover:border-neutral-700 transition-colors"
                  >
                    🎮 Create datapack
                  </button>
                </div>
              </div>

              {project.status === 'running' && project.server_port && (
                <div className="bg-emerald-900/20 border border-emerald-800/50 rounded-xl p-4">
                  <div className="text-emerald-400 font-medium mb-2">Server Running!</div>
                  <div className="text-neutral-400 text-sm mb-2">
                    Connect in Minecraft with:
                  </div>
                  <div className="flex items-center gap-2">
                    <code className="bg-neutral-800 px-3 py-2 rounded text-white font-mono">
                      {SERVER_VM_IP}:{project.server_port}
                    </code>
                    <button
                      onClick={() => navigator.clipboard.writeText(`${SERVER_VM_IP}:${project.server_port}`)}
                      className="px-3 py-2 bg-neutral-800 hover:bg-neutral-700 rounded text-neutral-400 hover:text-white text-sm transition-colors"
                    >
                      Copy
                    </button>
                  </div>
                </div>
              )}

              {/* Download Server Files */}
              <div className="bg-neutral-900/50 border border-neutral-800 rounded-xl p-4">
                <div className="text-white font-medium mb-2">Download Server Files</div>
                <div className="text-neutral-400 text-sm mb-3">
                  Download your server configuration to replicate it elsewhere.
                </div>
                <div className="flex gap-2">
                  <button
                    onClick={() => { setShowFileBrowser(true); loadFileBrowser(''); }}
                    className="px-4 py-2 bg-neutral-800 hover:bg-neutral-700 rounded text-neutral-300 hover:text-white text-sm transition-colors"
                  >
                    Browse Files
                  </button>
                  <button
                    onClick={async () => {
                      const url = await getDownloadAllUrl()
                      if (url) window.open(url, '_blank')
                    }}
                    className="px-4 py-2 bg-emerald-600 hover:bg-emerald-500 rounded text-white text-sm transition-colors"
                  >
                    Download All (ZIP)
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* File Browser Modal */}
      {showFileBrowser && (
        <div 
          className="fixed inset-0 z-50 bg-black/80 flex items-center justify-center p-4"
          onClick={() => setShowFileBrowser(false)}
        >
          <div 
            className="bg-neutral-900 border border-neutral-700 rounded-xl w-full max-w-2xl max-h-[80vh] flex flex-col shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            {/* Header */}
            <div className="flex items-center justify-between px-4 py-3 border-b border-neutral-700">
              <div className="flex items-center gap-2">
                <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="text-emerald-400">
                  <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />
                </svg>
                <span className="text-white font-medium">Server Files</span>
              </div>
              <button 
                onClick={() => setShowFileBrowser(false)}
                className="text-neutral-400 hover:text-white p-1"
              >
                <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                  <line x1="18" y1="6" x2="6" y2="18"></line>
                  <line x1="6" y1="6" x2="18" y2="18"></line>
                </svg>
              </button>
            </div>
            
            {/* Breadcrumb + Download All */}
            <div className="px-4 py-2 border-b border-neutral-800 flex items-center justify-between">
              <div className="flex items-center gap-1 text-sm">
                <button 
                  onClick={() => loadFileBrowser('')}
                  className="text-neutral-400 hover:text-white"
                >
                  ~
                </button>
                {fileBrowserPath && fileBrowserPath.split('/').filter(Boolean).map((part, i, arr) => (
                  <span key={i} className="flex items-center gap-1">
                    <span className="text-neutral-600">/</span>
                    <button 
                      onClick={() => loadFileBrowser(arr.slice(0, i + 1).join('/'))}
                      className="text-neutral-400 hover:text-white"
                    >
                      {part}
                    </button>
                  </span>
                ))}
              </div>
              
              {/* Download All button */}
              <button
                onClick={async () => {
                  const url = await getDownloadAllUrl()
                  if (url) window.open(url, '_blank')
                }}
                className="flex items-center gap-1.5 px-2 py-1 text-xs text-emerald-400 hover:text-emerald-300 hover:bg-neutral-800 rounded transition-colors"
                title="Download all files as ZIP"
              >
                <svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                  <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                  <polyline points="7 10 12 15 17 10" />
                  <line x1="12" y1="15" x2="12" y2="3" />
                </svg>
                Download All
              </button>
            </div>
            
            {/* Content */}
            <div className="flex-1 overflow-hidden flex">
              {/* File list */}
              <div className={`${selectedFile ? 'w-1/2 border-r border-neutral-700' : 'w-full'} overflow-y-auto`}>
                {fileBrowserLoading ? (
                  <div className="flex items-center justify-center py-8">
                    <div className="w-6 h-6 border-2 border-emerald-400 border-t-transparent rounded-full animate-spin" />
                  </div>
                ) : (
                  <div className="divide-y divide-neutral-800">
                    {/* Go up button */}
                    {fileBrowserPath && (
                      <button
                        onClick={navigateUp}
                        className="w-full px-4 py-2 flex items-center gap-3 hover:bg-neutral-800 text-left"
                      >
                        <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="text-neutral-500">
                          <path d="M15 18l-6-6 6-6" />
                        </svg>
                        <span className="text-neutral-400">..</span>
                      </button>
                    )}
                    
                    {fileBrowserItems.map((item) => (
                      <div
                        key={item.name}
                        className="w-full px-4 py-2 flex items-center gap-3 hover:bg-neutral-800 group"
                      >
                        <button
                          onClick={() => {
                            const newPath = fileBrowserPath ? `${fileBrowserPath}/${item.name}` : item.name
                            if (item.type === 'folder') {
                              loadFileBrowser(newPath)
                            } else {
                              openFile(newPath)
                            }
                          }}
                          className="flex-1 flex items-center gap-3 text-left"
                        >
                          {item.type === 'folder' ? (
                            <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="text-emerald-400 flex-shrink-0">
                              <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />
                            </svg>
                          ) : (
                            <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="text-neutral-400 flex-shrink-0">
                              <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                              <polyline points="14 2 14 8 20 8" />
                            </svg>
                          )}
                          <span className="flex-1 text-white truncate">{item.name}</span>
                          <span className="text-neutral-500 text-xs">{formatFileSize(item.size)}</span>
                        </button>
                        
                        {/* Download button for files */}
                        {item.type === 'file' && (
                          <button
                            onClick={async (e) => {
                              e.stopPropagation()
                              const filePath = fileBrowserPath ? `${fileBrowserPath}/${item.name}` : item.name
                              const url = await getDownloadUrl(filePath)
                              if (url) window.open(url, '_blank')
                            }}
                            className="p-1 text-neutral-500 hover:text-white opacity-0 group-hover:opacity-100 transition-opacity"
                            title="Download file"
                          >
                            <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                              <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                              <polyline points="7 10 12 15 17 10" />
                              <line x1="12" y1="15" x2="12" y2="3" />
                            </svg>
                          </button>
                        )}
                      </div>
                    ))}
                    
                    {fileBrowserItems.length === 0 && !fileBrowserLoading && (
                      <div className="px-4 py-8 text-center text-neutral-500">
                        Empty folder
                      </div>
                    )}
                  </div>
                )}
              </div>
              
              {/* File preview */}
              {selectedFile && (
                <div className="w-1/2 flex flex-col">
                  <div className="px-4 py-2 border-b border-neutral-800 flex items-center justify-between">
                    <span className="text-sm text-neutral-400 truncate">{selectedFile.path.split('/').pop()}</span>
                    <div className="flex items-center gap-2">
                      {/* Download button */}
                      <button 
                        onClick={async () => {
                          const url = await getDownloadUrl(selectedFile.path)
                          if (url) window.open(url, '_blank')
                        }}
                        className="text-neutral-500 hover:text-white"
                        title="Download file"
                      >
                        <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                          <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                          <polyline points="7 10 12 15 17 10" />
                          <line x1="12" y1="15" x2="12" y2="3" />
                        </svg>
                      </button>
                      {/* Close button */}
                      <button 
                        onClick={() => setSelectedFile(null)}
                        className="text-neutral-500 hover:text-white"
                      >
                        <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                          <line x1="18" y1="6" x2="6" y2="18"></line>
                          <line x1="6" y1="6" x2="18" y2="18"></line>
                        </svg>
                      </button>
                    </div>
                  </div>
                  <div className="flex-1 overflow-auto p-4">
                    <pre className="text-xs text-neutral-300 font-mono whitespace-pre-wrap break-all">
                      {selectedFile.content}
                    </pre>
                  </div>
                  <div className="px-4 py-2 border-t border-neutral-800 text-xs text-neutral-500">
                    {formatFileSize(selectedFile.size)}
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </main>
  )
}

