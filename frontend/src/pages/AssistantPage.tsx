import { useState, useRef, useEffect } from 'react';
import { Send, Sparkles, ChevronDown, Circle, FileText, Loader2, ExternalLink, Terminal, X, Image as ImageIcon, Download, Copy, RotateCcw, Paperclip, Camera, Trash2 } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import axios from 'axios';
import { sendChat, getConversation, generateImage, getImageGenerationHistory, getImageGenerationJob, getGeneratedImageUrl, getGeneratedImageDownloadUrl, uploadChatAttachment, deleteChatAttachment, getChatAttachmentUrl } from '../services/api';
import DocumentViewerModal from '../components/DocumentViewerModal';
import type { ChatAttachment, ChatMessage, ChatResponse, ImageEngineStatus, ImageGenerationJob, ImageResolution, ModelInfo, Source } from '../types';

const isImageGenerationRequest = (message: string): boolean => {
  const startsWithGenerationRequest =
    /^\s*(?:(?:please|can you|could you|would you)\s+)?(?:create|generate|make|draw|paint|illustrate)\b/i.test(message)
    || /^\s*i\s+(?:want|need)\s+you\s+to\s+(?:create|generate|make|draw|paint|illustrate)\b/i.test(message);
  return startsWithGenerationRequest
    && /\b(?:image|picture|illustration|artwork|photo|portrait|wallpaper)\b/i.test(message);
};

const cleanAssistantOutput = (text: string): string => text
  .replace(/<think\b[^>]*>[\s\S]*?<\/think\s*>/gi, '')
  .replace(/<think\b[^>]*>[\s\S]*$/i, '')
  .replace(/<\/?think\b[^>]*>/gi, '')
  .replace(/\n{3,}/g, '\n\n')
  .trim();

const mergeImageJobs = (
  existing: ImageGenerationJob[],
  incoming: ImageGenerationJob[],
): ImageGenerationJob[] => {
  const statusRank: Record<ImageGenerationJob['status'], number> = {
    queued: 0,
    generating: 1,
    completed: 2,
    failed: 2,
  };
  const jobs = new Map(existing.map(job => [job.image_id, job]));
  for (const job of incoming) {
    const previous = jobs.get(job.image_id);
    if (!previous || statusRank[job.status] >= statusRank[previous.status]) {
      jobs.set(job.image_id, job);
    }
  }
  return Array.from(jobs.values()).sort(
    (first, second) => new Date(second.created_at).getTime() - new Date(first.created_at).getTime(),
  );
};

interface Props {
  models: ModelInfo[];
  imageEngineStatus: ImageEngineStatus | null;
  selectedModel: string;
  onModelChange: (m: string) => void;
  activeConversationId?: string | null;
  setActiveConversationId?: (id: string | null) => void;
  onConversationUpdated?: () => void;
  draftInput?: string;
  setDraftInput?: (val: string) => void;
  draftMessages?: ChatMessage[];
  setDraftMessages?: (msgs: ChatMessage[]) => void;
}

export default function AssistantPage({
  models,
  imageEngineStatus,
  selectedModel,
  onModelChange,
  activeConversationId,
  setActiveConversationId,
  onConversationUpdated,
  draftInput = '',
  setDraftInput,
  draftMessages = [],
  setDraftMessages,
}: Props) {
  const [messages, setMessages] = useState<ChatMessage[]>(draftMessages);
  const [inputsByConversation, setInputsByConversation] = useState<Record<string, string>>({});
  const [loadingConversationIds, setLoadingConversationIds] = useState<Set<string>>(new Set());
  const [attachmentsByConversation, setAttachmentsByConversation] = useState<Record<string, ChatAttachment[]>>({});
  const [uploadingAttachments, setUploadingAttachments] = useState(false);
  const [attachmentError, setAttachmentError] = useState('');
  const [cameraOpen, setCameraOpen] = useState(false);
  const [cameraError, setCameraError] = useState('');
  const [imagePreview, setImagePreview] = useState<{ src: string; alt: string } | null>(null);
  const [showModelMenu, setShowModelMenu] = useState(false);
  const [assistantMode, setAssistantMode] = useState<'chat' | 'image'>('chat');
  const [imagePrompt, setImagePrompt] = useState('');
  const [imageResolution, setImageResolution] = useState<ImageResolution>('512x512');
  const [selectedImageId, setSelectedImageId] = useState<string | null>(null);
  const [imageHistory, setImageHistory] = useState<ImageGenerationJob[]>([]);
  const [imageLoading, setImageLoading] = useState(false);
  const [imageError, setImageError] = useState('');
  const [activeViewerDoc, setActiveViewerDoc] = useState<{
    id: string;
    filename: string;
    file_type: string;
    size_bytes: number;
    chunks_count: number;
    status: string;
    full_text: string;
    chunks: Array<{ chunk_id: string; text: string }>;
    initialSlide?: number;
    highlightText?: string;
  } | null>(null);

  const messagesEnd = useRef<HTMLDivElement>(null);
  const imageInputRef = useRef<HTMLInputElement>(null);
  const cameraVideoRef = useRef<HTMLVideoElement>(null);
  const conversationLoadId = useRef(0);
  const conversationMessagesCache = useRef(new Map<string, ChatMessage[]>());
  const imageHistoryRef = useRef(imageHistory);
  const activeConversationIdRef = useRef(activeConversationId);
  imageHistoryRef.current = imageHistory;
  activeConversationIdRef.current = activeConversationId;

  const handleInputChange = (val: string) => {
    const key = activeConversationId || '__draft__';
    setInputsByConversation(current => ({ ...current, [key]: val }));
    if (!activeConversationId) setDraftInput?.(val);
  };

  const updateMessages = (newMsgs: ChatMessage[] | ((prev: ChatMessage[]) => ChatMessage[])) => {
    setMessages(prev => {
      const updated = typeof newMsgs === 'function' ? newMsgs(prev) : newMsgs;
      if (activeConversationId) conversationMessagesCache.current.set(activeConversationId, updated);
      return updated;
    });
  };

  useEffect(() => {
    if (!activeConversationId) setDraftMessages?.(messages);
  }, [activeConversationId, messages]);

  useEffect(() => {
    messagesEnd.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  useEffect(() => {
    const loadId = ++conversationLoadId.current;
    if (!activeConversationId) {
      setMessages(draftMessages);
      return;
    }

    const cachedMessages = conversationMessagesCache.current.get(activeConversationId);
    setMessages(cachedMessages || []);
    const loadConversation = async () => {
      try {
        const conv = await getConversation(activeConversationId);
        if (loadId !== conversationLoadId.current) return;
        if (conv) {
          const loadedMsgs: ChatMessage[] = (conv.messages || []).map(m => {
            const rawSources = (m as any).sources;
            let parsedSources: any[] = [];
            if (rawSources) {
              try {
                parsedSources = typeof rawSources === 'string' ? JSON.parse(rawSources) : rawSources;
              } catch (e) {
                parsedSources = [];
              }
            }
            return {
              id: m.id,
              role: m.role as 'user' | 'assistant',
              content: m.content,
              timestamp: new Date(m.created_at),
              response: m.model ? {
                answer: m.content,
                answer_type: (m.answer_type as any) || 'dataset',
                confidence: m.confidence || 0,
                model: m.model || selectedModel,
                sources: Array.isArray(parsedSources) ? parsedSources : [],
                retrieval: { semantic_results: 0, keyword_results: 0, reranked_results: 0, unique_source_count: Array.isArray(parsedSources) ? parsedSources.length : 0 },
                response_time_ms: 0,
                conversation_id: activeConversationId,
              } : undefined,
              attachments: m.attachments || [],
            };
          });
          conversationMessagesCache.current.set(activeConversationId, loadedMsgs);
          setMessages(loadedMsgs);
          if (conv.images) {
            setImageHistory(current => mergeImageJobs(current, conv.images!));
          }
          const sentAttachmentIds = new Set(
            loadedMsgs.flatMap(message =>
              (message.attachments || []).map(attachment => attachment.id)
            )
          );
          const unsentAttachments = (conv.attachments || []).filter(
            attachment => !sentAttachmentIds.has(attachment.id)
          );
          setAttachmentsByConversation(current => ({
            ...current,
            [activeConversationId]: [
              ...unsentAttachments,
              ...(current[activeConversationId] || []).filter(
                attachment => !unsentAttachments.some(item => item.id === attachment.id)
              ),
            ],
          }));
        }
      } catch (err) {
        if (loadId === conversationLoadId.current) {
          console.warn('Conversation not found or deleted:', activeConversationId);
        }
      }
    };

    loadConversation();
    return () => {
      conversationLoadId.current += 1;
    };
  }, [activeConversationId]);

  const currentModel = models.find(m => m.id === selectedModel);
  const loading = loadingConversationIds.has(activeConversationId || '__draft__');
  const attachmentKey = activeConversationId || '__draft__';
  const input = inputsByConversation[attachmentKey] ?? (
    activeConversationId ? '' : draftInput
  );
  const pendingAttachments = attachmentsByConversation[attachmentKey] || [];
  const imageEngineAvailable = (
    imageEngineStatus?.status === 'online' || imageEngineStatus?.status === 'generating'
  ) && imageEngineStatus.checkpoint_ready === true;
  const conversationImages = imageHistory.filter(image =>
    activeConversationId
      ? image.conversation_id === activeConversationId
      : !image.conversation_id
  );
  const imageJob = conversationImages.find(image => image.image_id === selectedImageId)
    || conversationImages[0]
    || null;
  const conversationTimeline = [
    ...messages.map(message => ({
      kind: 'message' as const,
      id: message.id,
      timestamp: message.timestamp.getTime(),
      message,
    })),
    ...conversationImages.map(image => ({
      kind: 'image' as const,
      id: image.image_id,
      timestamp: new Date(image.created_at).getTime(),
      image,
    })),
  ].sort((first, second) => first.timestamp - second.timestamp);

  useEffect(() => {
    if (!activeConversationId) return;
    let active = true;
    getImageGenerationHistory(activeConversationId)
      .then(({ images }) => {
        if (active) setImageHistory(current => mergeImageJobs(current, images));
      })
      .catch(() => {
        if (active) setImageError('Could not load generated images for this conversation.');
      });
    return () => {
      active = false;
    };
  }, [activeConversationId]);

  useEffect(() => {
    if (assistantMode !== 'image') return;

    let active = true;
    getImageGenerationHistory()
      .then(({ images }) => {
        if (!active) return;
        setImageHistory(current => mergeImageJobs(current, images));
        setImageError('');
        setSelectedImageId(current => current || images[0]?.image_id || null);
      })
      .catch((err) => {
        if (!active) return;
        const detail = axios.isAxiosError<{ detail?: string }>(err)
          ? err.response?.data?.detail || err.message
          : err instanceof Error ? err.message : 'Unknown error';
        setImageError(`Could not load generated image history: ${detail}`);
      });

    return () => {
      active = false;
    };
  }, [assistantMode]);

  useEffect(() => {
    if (imageEngineStatus?.status !== 'online') return;

    let active = true;
    getImageGenerationHistory()
      .then(({ images }) => {
        if (!active) return;
        setImageHistory(current => mergeImageJobs(current, images));
        setImageError('');
        setSelectedImageId(current => current || images[0]?.image_id || null);
      })
      .catch((err) => {
        if (!active) return;
        const detail = axios.isAxiosError<{ detail?: string }>(err)
          ? err.response?.data?.detail || err.message
          : err instanceof Error ? err.message : 'Unknown error';
        setImageError(`Could not refresh generated image history: ${detail}`);
      });

    return () => {
      active = false;
    };
  }, [imageEngineStatus?.status]);

  useEffect(() => {
    if (!cameraOpen) return;
    let active = true;
    let stream: MediaStream | null = null;
    setCameraError('');

    if (!navigator.mediaDevices?.getUserMedia) {
      setCameraError('Camera access is not available in this browser.');
      return;
    }

    navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: 'environment' } },
      audio: false,
    }).then(cameraStream => {
      if (!active) {
        cameraStream.getTracks().forEach(track => track.stop());
        return;
      }
      stream = cameraStream;
      if (cameraVideoRef.current) cameraVideoRef.current.srcObject = cameraStream;
    }).catch(() => {
      if (active) setCameraError('Camera permission was denied or no camera is available.');
    });

    return () => {
      active = false;
      stream?.getTracks().forEach(track => track.stop());
    };
  }, [cameraOpen]);

  useEffect(() => {
    let active = true;
    let timeoutId: number;
    let polling = false;
    const pollActiveJobs = async () => {
      if (polling) return;
      const activeJobs = imageHistoryRef.current.filter(
        job => job.status === 'queued' || job.status === 'generating'
      );
      if (activeJobs.length === 0) {
        if (active) timeoutId = window.setTimeout(pollActiveJobs, 1500);
        return;
      }
      polling = true;
      try {
        const updates = await Promise.all(
          activeJobs.map(job => getImageGenerationJob(job.image_id))
        );
        if (!active) return;
        setImageHistory(current => mergeImageJobs(current, updates));
        setImageError('');
        if (updates.some(job => job.status === 'completed' || job.status === 'failed')) {
          window.dispatchEvent(new Event('nexus_status_updated'));
        }
      } catch (error) {
        if (!active) return;
        if (axios.isAxiosError(error) && error.response?.status === 404) {
          try {
            const { images } = await getImageGenerationHistory();
            if (active) setImageHistory(current => mergeImageJobs(current, images));
          } catch {
            if (active) setImageError('Could not refresh generated image history. Retrying...');
          }
        } else {
          setImageError('Could not refresh generation status. Retrying...');
        }
      } finally {
        polling = false;
        if (active) timeoutId = window.setTimeout(pollActiveJobs, 1500);
      }
    };

    timeoutId = window.setTimeout(pollActiveJobs, 1000);
    return () => {
      active = false;
      window.clearTimeout(timeoutId);
    };
  }, []);

  const handleImageFiles = async (files: FileList | File[]) => {
    const selectedFiles = Array.from(files);
    if (selectedFiles.length === 0 || uploadingAttachments) return;
    if (pendingAttachments.length + selectedFiles.length > 4) {
      setAttachmentError('You can attach up to 4 images to one message.');
      return;
    }

    const initialActiveConversationId = activeConversationIdRef.current;
    let targetConversationId = initialActiveConversationId || undefined;
    setUploadingAttachments(true);
    setAttachmentError('');

    try {
      for (const file of selectedFiles) {
        if (!file.type.startsWith('image/')) {
          throw new Error(`${file.name} is not an image.`);
        }
        if (file.size > 10 * 1024 * 1024) {
          throw new Error(`${file.name} is larger than 10 MB.`);
        }
        const result = await uploadChatAttachment(file, targetConversationId);
        const previousKey = targetConversationId || '__draft__';
        const nextKey = result.conversation_id;
        setAttachmentsByConversation(current => {
          const previous = current[previousKey] || [];
          const destination = previousKey === nextKey ? previous : [
            ...(current[nextKey] || []),
            ...previous,
          ];
          return {
            ...current,
            [previousKey]: previousKey === nextKey ? previous : [],
            [nextKey]: [
              ...destination.filter(item => item.id !== result.attachment.id),
              result.attachment,
            ],
          };
        });
        targetConversationId = result.conversation_id;
        if (
          !initialActiveConversationId
          && activeConversationIdRef.current === initialActiveConversationId
        ) {
          setActiveConversationId?.(result.conversation_id);
        }
      }
      onConversationUpdated?.();
    } catch (error) {
      setAttachmentError(error instanceof Error ? error.message : 'Image upload failed.');
    } finally {
      setUploadingAttachments(false);
    }
  };

  const removePendingAttachment = async (attachment: ChatAttachment) => {
    try {
      await deleteChatAttachment(attachment.id, attachment.conversation_id);
      setAttachmentsByConversation(current => ({
        ...current,
        [attachment.conversation_id]: (current[attachment.conversation_id] || [])
          .filter(item => item.id !== attachment.id),
      }));
      setAttachmentError('');
    } catch (error) {
      const detail = axios.isAxiosError<{ detail?: string }>(error)
        ? error.response?.data?.detail || error.message
        : error instanceof Error ? error.message : 'Could not remove the image.';
      setAttachmentError(detail);
    }
  };

  const captureCameraImage = () => {
    const video = cameraVideoRef.current;
    if (!video || video.videoWidth === 0 || video.videoHeight === 0) {
      setCameraError('The camera is not ready yet.');
      return;
    }
    const canvas = document.createElement('canvas');
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    const context = canvas.getContext('2d');
    if (!context) {
      setCameraError('Could not capture an image from the camera.');
      return;
    }
    context.drawImage(video, 0, 0, canvas.width, canvas.height);
    canvas.toBlob(blob => {
      if (!blob) {
        setCameraError('Could not capture an image from the camera.');
        return;
      }
      const photo = new File([blob], `camera-${Date.now()}.jpg`, { type: 'image/jpeg' });
      void handleImageFiles([photo]);
      setCameraOpen(false);
    }, 'image/jpeg', 0.9);
  };

  const handleSend = async () => {
    const text = input.trim() || (pendingAttachments.length ? 'Describe this image.' : '');
    if (!text || loading || uploadingAttachments) return;
    const imageRequest = isImageGenerationRequest(text);
    const requestedConversationId = activeConversationId;
    const requestKey = requestedConversationId || '__draft__';
    const sentAttachments = [...pendingAttachments];
    if (sentAttachments.length > 0) {
      setAttachmentsByConversation(current => ({
        ...current,
        [requestKey]: (current[requestKey] || []).filter(
          attachment => !sentAttachments.some(item => item.id === attachment.id)
        ),
      }));
    }
    handleInputChange('');

    const userMsg: ChatMessage = {
      id: Date.now().toString(),
      role: 'user',
      content: text,
      timestamp: new Date(),
      attachments: sentAttachments,
    };
    updateMessages(prev => [...prev, userMsg]);
    setLoadingConversationIds(current => new Set(current).add(requestKey));

    try {
      if (imageRequest) {
        if (!imageEngineAvailable) {
          throw new Error(
            imageEngineStatus?.checkpoint_error
            || 'Image generation is unavailable. Start ComfyUI and make sure its checkpoint is ready.',
          );
        }
        const job = await generateImage({
          prompt: text,
          resolution: imageResolution,
          conversation_id: requestedConversationId || undefined,
          record_in_conversation: true,
        });
        setImageHistory(current => mergeImageJobs(current, [job]));
        setSelectedImageId(job.image_id);
        if (
          job.conversation_id
          && job.conversation_id !== requestedConversationId
          && activeConversationIdRef.current === requestedConversationId
        ) {
          setActiveConversationId?.(job.conversation_id);
        }
        onConversationUpdated?.();
        window.dispatchEvent(new Event('nexus_status_updated'));
        return;
      }

      const res: ChatResponse = await sendChat({
        message: text,
        model: selectedModel,
        conversation_id: activeConversationId || undefined,
        attachment_ids: sentAttachments.map(attachment => attachment.id),
        use_knowledge_base: true,
      });

      if (activeConversationIdRef.current === requestedConversationId) {
        if (res.conversation_id && res.conversation_id !== requestedConversationId) {
          setActiveConversationId?.(res.conversation_id);
        }
      }
      onConversationUpdated?.();

      if (activeConversationIdRef.current !== requestedConversationId) return;
      const aiMsg: ChatMessage = {
        id: (Date.now() + 1).toString(),
        role: 'assistant',
        content: res.answer,
        timestamp: new Date(),
        response: res,
      };
      updateMessages(prev => [...prev, aiMsg]);
    } catch (err: any) {
      if (activeConversationIdRef.current !== requestedConversationId) return;
      const errText = err.response?.data?.detail || err.message || 'An error occurred.';
      const errMsg: ChatMessage = {
        id: (Date.now() + 1).toString(),
        role: 'assistant',
        content: errText,
        timestamp: new Date(),
      };
      updateMessages(prev => [...prev, errMsg]);
    } finally {
      setLoadingConversationIds(current => {
        const next = new Set(current);
        next.delete(requestKey);
        return next;
      });
    }
  };

  const handleGenerateImage = async (
    promptOverride?: string,
    resolutionOverride?: ImageResolution
  ) => {
    const prompt = (promptOverride ?? imagePrompt).trim();
    const resolution = resolutionOverride ?? imageResolution;
    if (!prompt || imageLoading || !imageEngineAvailable) return;

    const requestedConversationId = activeConversationId;
    if (promptOverride) setImagePrompt(prompt);
    setImageLoading(true);
    setImageError('');
    try {
      const job = await generateImage({
        prompt,
        resolution,
        conversation_id: requestedConversationId || undefined,
      });
      setImagePrompt(current => current === prompt ? '' : current);
      setImageHistory(current => [
        job,
        ...current.filter(item => item.image_id !== job.image_id),
      ]);
      setSelectedImageId(job.image_id);
      if (
        job.conversation_id
        && job.conversation_id !== requestedConversationId
        && activeConversationIdRef.current === requestedConversationId
      ) {
        setActiveConversationId?.(job.conversation_id);
      }
      onConversationUpdated?.();
      window.dispatchEvent(new Event('nexus_status_updated'));
    } catch (err) {
      const detail = axios.isAxiosError<{ detail?: string }>(err)
        ? err.response?.data?.detail || err.message
        : err instanceof Error ? err.message : 'Image generation could not be started.';
      setImageError(detail);
    } finally {
      setImageLoading(false);
    }
  };

  const handleCopyPrompt = async (prompt: string) => {
    try {
      await navigator.clipboard.writeText(prompt);
      setImageError('');
    } catch {
      setImageError('Could not copy the prompt to the clipboard.');
    }
  };

  const handleOpenSourceViewer = (src: Source) => {
    const fileExt = src.file_name.split('.').pop()?.toLowerCase() || 'pdf';
    const targetSlide = (src.slides && src.slides.length > 0) ? src.slides[0] : ((src.pages && src.pages.length > 0) ? src.pages[0] : (src.slide_number || src.page || 1));

    setActiveViewerDoc({
      id: src.document_id || src.file_name,
      filename: src.file_name,
      file_type: src.file_type || fileExt,
      size_bytes: 0,
      chunks_count: src.chunk_count || 1,
      status: 'indexed',
      full_text: '',
      chunks: [],
      initialSlide: targetSlide,
      highlightText: src.snippet,
    });
  };

  return (
    <div className="relative flex-1 flex flex-col h-full bg-[#E4E2DD] text-[#1E1E1E] overflow-hidden slide-up">
      {/* Background Blobs */}
      <div className="absolute -top-20 -left-20 w-96 h-96 rounded-full bg-[#DB4A2B]/20 multiply-blob pointer-events-none" />
      <div className="absolute top-1/3 -right-20 w-96 h-96 rounded-full bg-[#F8A348]/25 multiply-blob pointer-events-none" />
      <div className="absolute -bottom-20 left-1/3 w-96 h-96 rounded-full bg-[#FF89A9]/20 multiply-blob pointer-events-none" />

      {/* Top bar */}
      <div className="relative z-10 flex items-center justify-between px-6 py-4 border-b-2 border-[#1E1E1E] bg-[#E4E2DD]/90 backdrop-blur-md">
        <div className="flex items-center gap-3">
          <span className="font-mono text-xs font-bold uppercase tracking-widest text-[#DB4A2B] bg-[#1E1E1E] text-white px-2 py-0.5 border border-[#1E1E1E]">MASTER RAG</span>
          <h2 className="font-display text-lg font-bold tracking-tight text-[#1E1E1E]">Enterprise Assistant</h2>
        </div>

        {/* Model selector */}
        {assistantMode === 'chat' && <div className="relative">
          <button
            onClick={() => setShowModelMenu(!showModelMenu)}
            className="flex items-center gap-2.5 px-3.5 py-1.5 bg-white border-2 border-[#1E1E1E] shadow-[3px_3px_0px_#1E1E1E] hover:shadow-[5px_5px_0px_#1E1E1E] transition-all text-xs font-bold uppercase"
          >
            <Circle className={`w-2.5 h-2.5 fill-current ${currentModel?.available !== false ? 'text-[#DB4A2B]' : 'text-gray-400'}`} />
            <span className="text-[#1E1E1E]">{currentModel?.name || (selectedModel === 'local_qwen' ? 'Ollama (gemma3:4b)' : selectedModel)}</span>
            <ChevronDown className="w-3.5 h-3.5 text-[#1E1E1E]" />
          </button>

          {showModelMenu && (
            <div className="absolute right-0 mt-2 w-56 bg-white border-2 border-[#1E1E1E] shadow-[6px_6px_0px_#1E1E1E] z-50 py-1">
              {models.map(m => (
                <button
                  key={m.id}
                  onClick={() => { onModelChange(m.id); setShowModelMenu(false); }}
                  className={`w-full flex items-center gap-3 px-3 py-2.5 text-xs text-left font-bold uppercase transition-colors
                    ${m.id === selectedModel ? 'bg-[#DB4A2B] text-white' : 'text-[#1E1E1E] hover:bg-[#E4E2DD]'}`}
                >
                  <Circle className={`w-2 h-2 fill-current flex-shrink-0 ${m.available ? 'text-emerald-400' : 'text-gray-400'}`} />
                  <div className="flex-1">
                    <p className="font-bold">{m.name}</p>
                    <p className="font-mono text-[9px] opacity-80 mt-0.5">
                      {m.provider === 'lmstudio' ? 'LOCAL ONLY' : (m.available ? 'READY' : 'OFFLINE')}
                    </p>
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>}
      </div>

      {/* Messages area */}
      <div className="relative z-10 flex-1 overflow-y-auto px-6 py-6">
        {assistantMode === 'chat' ? (
          messages.length === 0 && conversationImages.length === 0 ? (
            <EmptyState />
          ) : (
            <div className="max-w-3xl mx-auto space-y-6">
              {conversationTimeline.map(item => item.kind === 'message' ? (
                <MessageBubble
                  key={`message-${item.id}`}
                  message={item.message}
                  onOpenSource={handleOpenSourceViewer}
                  onPreviewImage={(src, alt) => setImagePreview({ src, alt })}
                />
              ) : (
                <GeneratedImageMessage
                  key={`image-${item.id}`}
                  image={item.image}
                          showPrompt={!messages.some(message =>
                            message.role === 'user'
                            && message.content === item.image.prompt
                            && Math.abs(
                              message.timestamp.getTime() - new Date(item.image.created_at).getTime(),
                            ) < 10000
                          )}
                  onPreviewImage={(src, alt) => setImagePreview({ src, alt })}
                />
              ))}
              {loading && <TypingIndicator model={currentModel?.name || selectedModel} />}
              <div ref={messagesEnd} />
            </div>
          )
        ) : (
          <ImageGenerationWorkspace
            job={imageJob}
            history={conversationImages}
            status={imageEngineStatus}
            error={imageError}
            onGenerateAgain={() => {
              if (imageJob) void handleGenerateImage(imageJob.prompt, imageJob.resolution);
            }}
            onCopyPrompt={handleCopyPrompt}
            onSelectImage={job => setSelectedImageId(job.image_id)}
          />
        )}
      </div>

      {/* Input bar */}
      <div className="relative z-10 px-6 py-4 border-t-2 border-[#1E1E1E] bg-[#E4E2DD]">
        <div className="max-w-3xl mx-auto">
          <div role="tablist" aria-label="Assistant mode" className="inline-flex border-2 border-[#1E1E1E] shadow-[3px_3px_0px_#1E1E1E] mb-3">
            <button
              type="button"
              role="tab"
              aria-selected={assistantMode === 'chat'}
              onClick={() => setAssistantMode('chat')}
              className={`flex items-center gap-2 px-4 py-2 font-mono text-[10px] sm:text-xs font-bold uppercase tracking-wider transition-colors ${assistantMode === 'chat' ? 'bg-[#1E1E1E] text-white' : 'bg-white text-[#1E1E1E] hover:bg-[#DB4A2B] hover:text-white'}`}
            >
              <Send className="w-3.5 h-3.5" /> Chat Mode
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={assistantMode === 'image'}
              onClick={() => setAssistantMode('image')}
              className={`flex items-center gap-2 px-4 py-2 border-l-2 border-[#1E1E1E] font-mono text-[10px] sm:text-xs font-bold uppercase tracking-wider transition-colors ${assistantMode === 'image' ? 'bg-[#DB4A2B] text-white' : 'bg-white text-[#1E1E1E] hover:bg-[#DB4A2B] hover:text-white'}`}
            >
              <ImageIcon className="w-3.5 h-3.5" /> Image Generation
            </button>
          </div>

          {assistantMode === 'chat' ? (
            <form onSubmit={(e) => { e.preventDefault(); void handleSend(); }} className="space-y-3">
              <input
                ref={imageInputRef}
                type="file"
                accept="image/jpeg,image/png,image/webp"
                multiple
                className="hidden"
                onChange={event => {
                  const files = event.currentTarget.files;
                  if (files) void handleImageFiles(files);
                  event.currentTarget.value = '';
                }}
              />
              {pendingAttachments.length > 0 && (
                <div className="flex flex-wrap gap-2">
                  {pendingAttachments.map(attachment => (
                    <div
                      key={attachment.id}
                      className="relative flex items-center gap-2 border-2 border-[#1E1E1E] bg-white p-1.5 shadow-[2px_2px_0px_#1E1E1E]"
                    >
                      <button
                        type="button"
                        onClick={() => setImagePreview({
                          src: getChatAttachmentUrl(attachment.id),
                          alt: attachment.filename,
                        })}
                        className="cursor-zoom-in"
                        aria-label={`Preview ${attachment.filename}`}
                        title="Click to preview"
                      >
                        <img
                          src={getChatAttachmentUrl(attachment.id)}
                          alt={attachment.filename}
                          className="h-12 w-12 object-cover"
                        />
                      </button>
                      <span className="max-w-32 truncate text-xs font-medium">{attachment.filename}</span>
                      <button
                        type="button"
                        onClick={() => void removePendingAttachment(attachment)}
                        disabled={uploadingAttachments || loading}
                        className="p-1 text-[#1E1E1E] hover:text-[#DB4A2B]"
                        aria-label={`Remove ${attachment.filename}`}
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
              {attachmentError && (
                <p role="alert" className="border-2 border-[#1E1E1E] bg-[#FF89A9] px-3 py-2 text-xs font-bold">
                  {attachmentError}
                </p>
              )}
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => imageInputRef.current?.click()}
                  disabled={uploadingAttachments || pendingAttachments.length >= 4}
                  className="btn-secondary px-3"
                  aria-label="Upload an image"
                  title="Upload an image"
                >
                  {uploadingAttachments ? <Loader2 className="h-4 w-4 animate-spin" /> : <Paperclip className="h-4 w-4" />}
                </button>
                <button
                  type="button"
                  onClick={() => { setCameraError(''); setCameraOpen(true); }}
                  disabled={uploadingAttachments || pendingAttachments.length >= 4}
                  className="btn-secondary px-3"
                  aria-label="Take a photo with the camera"
                  title="Take a photo"
                >
                  <Camera className="h-4 w-4" />
                </button>
                <input
                  value={input}
                  onChange={e => handleInputChange(e.target.value)}
                  placeholder="Ask about your documents or attached image..."
                  className="input-field min-w-0 flex-1 font-sans font-medium text-sm"
                />
                <button
                  type="submit"
                  disabled={loading || uploadingAttachments || (!input.trim() && pendingAttachments.length === 0)}
                  className="btn-primary px-5"
                  aria-label="Send message"
                >
                  {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4 stroke-[3]" />}
                </button>
              </div>
            </form>
          ) : (
            <form onSubmit={(e) => { e.preventDefault(); handleGenerateImage(); }} className="space-y-3">
              <textarea
                value={imagePrompt}
                onChange={e => setImagePrompt(e.target.value)}
                placeholder="Describe the image you want to create..."
                maxLength={1000}
                rows={3}
                className="input-field w-full resize-y font-sans font-medium text-sm"
                aria-label="Image generation prompt"
              />
              <div className="flex flex-col sm:flex-row sm:items-center gap-3">
                <label className="flex items-center gap-2 font-mono text-[10px] font-bold uppercase tracking-wide">
                  Resolution
                  <select
                    value={imageResolution}
                    onChange={e => setImageResolution(e.target.value as ImageResolution)}
                    className="border-2 border-[#1E1E1E] bg-white px-2 py-2 text-xs font-sans"
                  >
                    <option value="384x384">384 × 384 (8 steps)</option>
                    <option value="512x512">512 × 512</option>
                    <option value="512x768">512 × 768</option>
                    <option value="768x512">768 × 512</option>
                  </select>
                </label>
                <div className="sm:ml-auto flex flex-wrap items-center gap-2">
                  <span className={`inline-flex items-center gap-1.5 border border-[#1E1E1E] px-2 py-1 font-mono text-[10px] font-bold uppercase ${imageEngineStatus?.status === 'online' ? 'bg-[#DB4A2B] text-white' : imageEngineStatus?.status === 'generating' ? 'bg-[#F8A348] text-[#1E1E1E]' : 'bg-black text-white'}`}>
                    <Circle className="w-1.5 h-1.5 fill-current" />
                    ComfyUI {imageEngineStatus?.status || 'checking'}
                  </span>
                  <button
                    type="button"
                    onClick={() => setImagePrompt('')}
                    disabled={!imagePrompt || imageLoading}
                    className="btn-secondary inline-flex items-center gap-2 px-3 py-2 text-xs"
                  >
                    <X className="w-3.5 h-3.5" /> Clear Prompt
                  </button>
                  <button
                    type="submit"
                    disabled={!imagePrompt.trim() || imageLoading || !imageEngineAvailable}
                    className="btn-primary inline-flex items-center gap-2 px-4 py-2 text-xs"
                  >
                    {imageLoading
                      ? <Loader2 className="w-4 h-4 animate-spin" />
                      : <Sparkles className="w-4 h-4" />}
                    Generate Image
                  </button>
                </div>
              </div>
            </form>
          )}
        </div>
      </div>

      {/* Document Viewer Modal */}
      {activeViewerDoc && (
        <DocumentViewerModal
          doc={activeViewerDoc}
          onClose={() => setActiveViewerDoc(null)}
          initialSlide={activeViewerDoc.initialSlide}
          highlightText={activeViewerDoc.highlightText}
        />
      )}
      {cameraOpen && (
        <div
          className="fixed inset-0 z-[70] flex items-center justify-center bg-black/70 p-4"
          role="dialog"
          aria-modal="true"
          aria-label="Take a photo"
        >
          <div className="w-full max-w-xl border-2 border-[#1E1E1E] bg-[#E4E2DD] p-4 shadow-[6px_6px_0px_#DB4A2B]">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="font-mono text-sm font-bold uppercase">Capture an image</h2>
              <button
                type="button"
                onClick={() => setCameraOpen(false)}
                className="p-1"
                aria-label="Close camera"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <video
              ref={cameraVideoRef}
              autoPlay
              playsInline
              className="max-h-[60vh] w-full bg-black object-contain"
            />
            {cameraError && <p role="alert" className="mt-3 text-sm font-bold text-red-700">{cameraError}</p>}
            <div className="mt-4 flex justify-end gap-2">
              <button type="button" className="btn-secondary px-4 py-2 text-xs" onClick={() => setCameraOpen(false)}>
                Cancel
              </button>
              <button
                type="button"
                className="btn-primary inline-flex items-center gap-2 px-4 py-2 text-xs"
                onClick={captureCameraImage}
                disabled={Boolean(cameraError) || uploadingAttachments}
              >
                <Camera className="h-4 w-4" /> Capture
              </button>
            </div>
          </div>
        </div>
      )}
      {imagePreview && (
        <ImagePreviewModal
          src={imagePreview.src}
          alt={imagePreview.alt}
          onClose={() => setImagePreview(null)}
        />
      )}
    </div>
  );
}

function ImageGenerationWorkspace({
  job,
  history,
  status,
  error,
  onGenerateAgain,
  onCopyPrompt,
  onSelectImage,
}: {
  job: ImageGenerationJob | null;
  history: ImageGenerationJob[];
  status: ImageEngineStatus | null;
  error: string;
  onGenerateAgain: () => void;
  onCopyPrompt: (prompt: string) => void;
  onSelectImage: (job: ImageGenerationJob) => void;
}) {
  const isGenerating = job?.status === 'queued' || job?.status === 'generating';

  return (
    <div className="max-w-4xl mx-auto space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-2 border-[#1E1E1E] bg-white p-4 shadow-[4px_4px_0px_#1E1E1E]">
        <div>
          <p className="font-mono text-[10px] font-bold uppercase tracking-widest text-[#DB4A2B]">Local image engine</p>
          <h1 className="font-display text-xl sm:text-2xl font-bold uppercase">Stable Diffusion 1.5</h1>
        </div>
        <span className={`inline-flex items-center gap-2 border-2 border-[#1E1E1E] px-3 py-1.5 font-mono text-xs font-bold uppercase ${status?.status === 'online' ? 'bg-[#DB4A2B] text-white' : status?.status === 'generating' ? 'bg-[#F8A348] text-[#1E1E1E]' : 'bg-black text-white'}`}>
          <Circle className="w-2 h-2 fill-current" />
          ComfyUI {status?.status || 'checking'}
        </span>
      </div>

      {error && (
        <div role="alert" className="border-2 border-[#1E1E1E] bg-[#FF89A9] px-4 py-3 text-sm font-bold shadow-[3px_3px_0px_#1E1E1E]">
          {error}
        </div>
      )}

      {status?.checkpoint_error && (
        <div role="alert" className="border-2 border-[#1E1E1E] bg-[#F8A348] p-4 text-sm shadow-[3px_3px_0px_#1E1E1E]">
          <p className="font-bold">{status.checkpoint_error}</p>
          {status.checkpoint_ready === false && status.checkpoint_download_url && (
            <a
              href={status.checkpoint_download_url}
              target="_blank"
              rel="noreferrer"
              className="mt-2 inline-block font-bold underline"
            >
              Download the required SD 1.5 checkpoint
            </a>
          )}
          {status.checkpoint_ready === false && (
            <p className="mt-1">Place the file in <code className="font-mono font-bold">{status.checkpoint_directory || 'ComfyUI/models/checkpoints/'}</code>, then restart ComfyUI.</p>
          )}
        </div>
      )}

      {!job && (
        <div className="flex min-h-64 flex-col items-center justify-center border-2 border-dashed border-[#1E1E1E]/50 bg-white/60 p-8 text-center">
          <div className="mb-4 flex h-14 w-14 items-center justify-center border-2 border-[#1E1E1E] bg-[#DB4A2B] text-white shadow-[4px_4px_0px_#1E1E1E]">
            <ImageIcon className="h-7 w-7" />
          </div>
          <h2 className="font-display text-xl font-bold uppercase">Your image will appear here</h2>
          <p className="mt-2 max-w-md text-sm text-[#1E1E1E]/70">
            Describe a scene below. NEXUS sends the prompt directly to your local ComfyUI engine, not to the RAG pipeline.
          </p>
        </div>
      )}

      {isGenerating && (
        <div className="flex min-h-64 flex-col items-center justify-center border-2 border-[#1E1E1E] bg-white p-8 text-center shadow-[4px_4px_0px_#1E1E1E]" aria-live="polite">
          <Loader2 className="mb-4 h-10 w-10 animate-spin text-[#DB4A2B]" />
          <h2 className="font-display text-2xl font-bold uppercase">Generating image...</h2>
          <p className="mt-2 max-w-lg text-sm text-[#1E1E1E]/70">
            {job.status === 'queued' ? 'Queued in ComfyUI.' : 'Stable Diffusion is rendering locally. CPU generation may take several minutes.'}
          </p>
          <span className="mt-4 badge-dataset">{job.resolution} · {job.resolution === '384x384' ? 8 : 16} steps · Batch size 1</span>
        </div>
      )}

      {job?.status === 'failed' && (
        <div className="border-2 border-[#1E1E1E] bg-white p-5 shadow-[4px_4px_0px_#1E1E1E]" role="alert">
          <h2 className="font-display text-xl font-bold uppercase text-[#DB4A2B]">Generation failed</h2>
          <p className="mt-2 text-sm">{job.error || 'ComfyUI could not generate this image.'}</p>
          <button type="button" onClick={onGenerateAgain} disabled={status?.status !== 'online' || status?.checkpoint_ready !== true} className="btn-primary mt-4 inline-flex items-center gap-2 text-xs">
            <RotateCcw className="h-4 w-4" /> Try Again
          </button>
        </div>
      )}

      {job?.status === 'completed' && job.image_url && (
        <div className="overflow-hidden border-2 border-[#1E1E1E] bg-white shadow-[5px_5px_0px_#1E1E1E]">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b-2 border-[#1E1E1E] bg-[#1E1E1E] px-4 py-3 text-white">
            <span className="font-mono text-xs font-bold uppercase tracking-wider">Generation complete</span>
            <span className="font-mono text-[10px] font-bold uppercase">{job.resolution} · Stable Diffusion 1.5</span>
          </div>
          <div className="bg-[#1E1E1E]/5 p-3 sm:p-5">
            <img
              src={getGeneratedImageUrl(job.image_id)}
              alt={`Generated image: ${job.prompt}`}
              className="mx-auto max-h-[60vh] w-full object-contain"
            />
          </div>
          <div className="flex flex-wrap gap-2 border-t-2 border-[#1E1E1E] p-4">
            <a href={getGeneratedImageDownloadUrl(job.image_id)} className="btn-primary inline-flex items-center gap-2 text-xs">
              <Download className="h-4 w-4" /> Download Image
            </a>
            <button type="button" onClick={onGenerateAgain} disabled={status?.status !== 'online' || status?.checkpoint_ready !== true} className="btn-secondary inline-flex items-center gap-2 text-xs">
              <RotateCcw className="h-4 w-4" /> Generate Again
            </button>
            <button type="button" onClick={() => onCopyPrompt(job.prompt)} className="btn-secondary inline-flex items-center gap-2 text-xs">
              <Copy className="h-4 w-4" /> Copy Prompt
            </button>
          </div>
        </div>
      )}

      {history.length > 0 && (
        <section aria-label="Generated image history" className="space-y-3">
          <div className="flex items-center justify-between gap-3">
            <h2 className="font-display text-lg font-bold uppercase">Generated history</h2>
            <span className="font-mono text-[10px] font-bold uppercase tracking-wider">{history.length} {history.length === 1 ? 'IMAGE' : 'IMAGES'}</span>
          </div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
            {history.map((item, index) => (
              <button
                type="button"
                key={item.image_id}
                onClick={() => onSelectImage(item)}
                disabled={isGenerating}
                aria-label={`View generated image: ${item.prompt}`}
                aria-pressed={job?.image_id === item.image_id}
                className={`overflow-hidden border-2 border-[#1E1E1E] bg-white text-left shadow-[3px_3px_0px_#1E1E1E] transition-all hover:-translate-y-0.5 hover:shadow-[4px_4px_0px_#DB4A2B] disabled:cursor-not-allowed disabled:opacity-60 ${job?.image_id === item.image_id ? 'ring-2 ring-[#DB4A2B] ring-offset-2' : ''}`}
              >
                <img
                  src={getGeneratedImageUrl(item.image_id)}
                  alt={item.prompt}
                  loading={index > 3 ? 'lazy' : 'eager'}
                  className="aspect-square w-full bg-[#1E1E1E]/5 object-cover"
                />
                <span className="block p-2">
                  {index === 0 && <span className="mb-1 block font-mono text-[9px] font-bold uppercase tracking-wider text-[#DB4A2B]">Latest</span>}
                  <span className="block line-clamp-2 text-xs font-medium">{item.prompt}</span>
                  <span className="mt-1 block font-mono text-[9px] font-bold uppercase text-[#1E1E1E]/60">{item.resolution}</span>
                </span>
              </button>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

/* ── Minimalist Clean Empty State (No Sample Cards) ──── */
function EmptyState() {
  return (
    <div className="flex flex-col items-center justify-center h-full text-center px-4 slide-up py-16">
      <div className="w-16 h-16 bg-[#DB4A2B] border-2 border-[#1E1E1E] shadow-[6px_6px_0px_#1E1E1E] flex items-center justify-center mb-6">
        <Sparkles className="w-8 h-8 text-white" />
      </div>

      <h1 className="font-display text-4xl sm:text-5xl font-bold tracking-tight text-[#1E1E1E] mb-2 uppercase">
        NEXUS RAG
      </h1>
      <h2 className="font-mono text-xs font-bold tracking-widest text-[#DB4A2B] uppercase mb-6 bg-[#1E1E1E] text-white px-3 py-1 border border-[#1E1E1E]">
        DOCUMENT INTELLIGENCE ASSISTANT
      </h2>

      <p className="font-sans text-sm font-medium text-[#1E1E1E]/80 max-w-md leading-relaxed">
        Ask precise questions about your uploaded documents. NEXUS retrieves factual evidence using multi-strategy hybrid search and local LLM reasoning.
      </p>
    </div>
  );
}

function GeneratedImageMessage({
  image,
  showPrompt = true,
  onPreviewImage,
}: {
  image: ImageGenerationJob;
  showPrompt?: boolean;
  onPreviewImage: (src: string, alt: string) => void;
}) {
  return (
    <div className="flex justify-end slide-up">
      <div className="w-full max-w-[85%] space-y-2">
        {showPrompt && (
          <div className="border-2 border-[#1E1E1E] bg-[#1E1E1E] p-3 text-sm text-[#E4E2DD] shadow-[4px_4px_0px_#DB4A2B]">
            <p className="mb-1 font-mono text-[10px] font-bold uppercase tracking-wider text-[#FF89A9]">Image prompt</p>
            <p className="font-medium">{image.prompt}</p>
          </div>
        )}
        <div className="overflow-hidden border-2 border-[#1E1E1E] bg-white p-3 shadow-[4px_4px_0px_#1E1E1E]">
          <div className="mb-2 flex items-center justify-between gap-3">
            <span className="font-mono text-[10px] font-bold uppercase tracking-wider">Generated image</span>
            <span className="shrink-0 font-mono text-[10px] font-bold uppercase text-[#DB4A2B]">
              {image.status}
            </span>
          </div>
          {image.status === 'completed' ? (
            <>
              <img
                src={getGeneratedImageUrl(image.image_id)}
                alt={`Generated image: ${image.prompt}`}
                onClick={() => onPreviewImage(
                  getGeneratedImageUrl(image.image_id),
                  `Generated image: ${image.prompt}`
                )}
                className="max-h-96 w-full cursor-zoom-in object-contain"
                title="Click to preview"
              />
              <a
                href={getGeneratedImageDownloadUrl(image.image_id)}
                className="btn-primary mt-3 inline-flex items-center gap-2 text-xs"
              >
                <Download className="h-4 w-4" /> Download Image
              </a>
            </>
          ) : image.status === 'failed' ? (
            <p role="alert" className="text-xs text-red-700">
              {image.error || 'Image generation failed.'}
            </p>
          ) : (
            <div className="flex items-center gap-2 py-6 text-xs font-mono" aria-live="polite">
              <Loader2 className="h-4 w-4 animate-spin" />
              Image generation is {image.status}.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

/* ── Message Bubble ──────────────────────────── */
function MessageBubble({
  message,
  onOpenSource,
  onPreviewImage,
}: {
  message: ChatMessage;
  onOpenSource: (src: Source) => void;
  onPreviewImage: (src: string, alt: string) => void;
}) {
  const [showDiagnostics, setShowDiagnostics] = useState(false);
  const [showSourcesPop, setShowSourcesPop] = useState(false);
  const isUser = message.role === 'user';
  const visibleContent = isUser ? message.content : cleanAssistantOutput(message.content);
  const res = message.response;

  // Deduplicate sources by document_id or file_name if present
  const uniqueSources: Source[] = [];
  if (res && res.sources && res.sources.length > 0) {
    const seen = new Set<string>();
    for (const src of res.sources) {
      const key = src.document_id || src.file_name;
      if (!seen.has(key)) {
        seen.add(key);
        uniqueSources.push(src);
      }
    }
  }

  const uniqueSourceCount = res?.retrieval?.unique_source_count || uniqueSources.length;

  return (
    <div className={`flex gap-3 ${isUser ? 'justify-end' : 'justify-start'} slide-up`}>
      <div className={`max-w-[85%] ${isUser ? 'order-1' : ''}`}>
        {/* Answer Content */}
        <div className={`border-2 border-[#1E1E1E] p-4 text-sm leading-relaxed
          ${isUser
            ? 'bg-[#1E1E1E] text-[#E4E2DD] shadow-[4px_4px_0px_#DB4A2B]'
            : 'bg-white text-[#1E1E1E] shadow-[4px_4px_0px_#1E1E1E]'
          }`}>
          {isUser ? (
            <>
              <p className="font-medium">{message.content}</p>
              {message.attachments && message.attachments.length > 0 && (
                <div className="mt-3 flex flex-wrap gap-2">
                  {message.attachments.map(attachment => (
                    <button
                      type="button"
                      key={attachment.id}
                      onClick={() => onPreviewImage(
                        getChatAttachmentUrl(attachment.id),
                        attachment.filename
                      )}
                      className="cursor-zoom-in"
                      aria-label={`Preview attached image ${attachment.filename}`}
                    >
                      <img
                        src={getChatAttachmentUrl(attachment.id)}
                        alt={attachment.filename}
                        className="h-28 w-28 border border-white/40 object-cover transition-transform hover:scale-105"
                      />
                    </button>
                  ))}
                </div>
              )}
            </>
          ) : (
            <div className="chat-markdown">
              <ReactMarkdown>{visibleContent}</ReactMarkdown>
            </div>
          )}
        </div>

        {/* Inline Sources Panel — flows naturally, never overlaps */}
        {!isUser && uniqueSources.length > 0 && (
          <div className="mt-2 w-full">
            {/* Toggle Button */}
            <button
              onClick={() => setShowSourcesPop(!showSourcesPop)}
              className="inline-flex items-center gap-1.5 font-mono text-xs font-bold bg-white text-[#1E1E1E] hover:bg-[#DB4A2B] hover:text-white border-2 border-[#1E1E1E] shadow-[2px_2px_0px_#1E1E1E] px-2.5 py-1 transition-all"
            >
              <FileText className="w-3.5 h-3.5 text-[#DB4A2B] group-hover:text-white" />
              <span>{uniqueSourceCount} {uniqueSourceCount === 1 ? 'SOURCE' : 'SOURCES'}</span>
              <ChevronDown className={`w-3.5 h-3.5 transition-transform duration-200 ${showSourcesPop ? 'rotate-180' : ''}`} />
            </button>

            {/* Expanded Source Cards — purely static flow, ZERO absolute/fixed */}
            {showSourcesPop && (
              <div className="mt-1.5 w-full border-2 border-[#1E1E1E] bg-white shadow-[4px_4px_0px_#1E1E1E] slide-up overflow-hidden">
                {/* Header */}
                <div className="flex items-center justify-between px-3 py-2 bg-[#1E1E1E] text-white">
                  <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-[#DB4A2B]">
                    CITED SOURCES ({uniqueSourceCount})
                  </span>
                  <button
                    onClick={() => setShowSourcesPop(false)}
                    className="text-white/60 hover:text-white transition-colors">
                    <X className="w-3.5 h-3.5" />
                  </button>
                </div>

                {/* Source Cards — vertically stacked */}
                <div className="divide-y divide-[#1E1E1E]/10 max-h-72 overflow-y-auto">
                  {uniqueSources.map((src, i) => (
                    <CompactSourceCard key={i} source={src} onOpen={() => onOpenSource(src)} />
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {/* Message Timestamp */}
        <p className={`mt-1 font-mono text-[10px] text-[#1E1E1E]/50 ${isUser ? 'text-right' : 'text-left'}`}>
          {message.timestamp
            ? message.timestamp.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
            : ''}
        </p>

        {/* Developer Diagnostics Toggle & Panel */}
        {import.meta.env.DEV && !isUser && res && (
          <div className="mt-2">
            <button
              onClick={() => setShowDiagnostics(!showDiagnostics)}
              className="flex items-center gap-1.5 font-mono text-[10px] font-bold text-gray-600 hover:text-[#1E1E1E] bg-white/70 border border-[#1E1E1E]/30 px-2 py-0.5 transition-colors"
            >
              <Terminal className="w-3 h-3 text-[#DB4A2B]" />
              {showDiagnostics ? 'HIDE DEVELOPER DIAGNOSTICS' : 'DEVELOPER DIAGNOSTICS'}
            </button>

            {showDiagnostics && (
              <div className="mt-1.5 p-3 bg-[#1E1E1E] text-white border border-[#1E1E1E] font-mono text-[10px] space-y-1 slide-up">
                <div className="flex justify-between border-b border-white/20 pb-1 mb-1">
                  <span className="text-white/60">MODEL:</span>
                  <span className="font-bold text-[#F8A348]">{res.model}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-white/60">RESPONSE TIME:</span>
                  <span>{res.response_time_ms} ms</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-white/60">ANSWER TYPE:</span>
                  <span className="uppercase text-[#DB4A2B] font-bold">{res.answer_type}</span>
                </div>
                {res.retrieval && (
                  <div className="flex justify-between">
                    <span className="text-white/60">CHUNKS (SEM/KEY/RERANK):</span>
                    <span>{res.retrieval.semantic_results} / {res.retrieval.keyword_results} / {res.retrieval.reranked_results}</span>
                  </div>
                )}
                {res.confidence > 0 && (
                  <div className="flex justify-between">
                    <span className="text-white/60">INTERNAL DENSE SCORE:</span>
                    <span>{(res.confidence * 100).toFixed(1)}%</span>
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function ImagePreviewModal({
  src,
  alt,
  onClose,
}: {
  src: string;
  alt: string;
  onClose: () => void;
}) {
  return (
    <div
      className="fixed inset-0 z-[80] flex items-center justify-center bg-black/80 p-4"
      role="dialog"
      aria-modal="true"
      aria-label="Image preview"
      onClick={event => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="relative max-h-[90vh] max-w-[95vw] border-2 border-[#1E1E1E] bg-white p-2 shadow-[6px_6px_0px_#DB4A2B]">
        <button
          type="button"
          onClick={onClose}
          className="absolute right-3 top-3 z-10 border-2 border-[#1E1E1E] bg-white p-2 text-[#1E1E1E] shadow-[2px_2px_0px_#1E1E1E] hover:bg-[#DB4A2B] hover:text-white"
          aria-label="Close image preview"
        >
          <X className="h-5 w-5" />
        </button>
        <img
          src={src}
          alt={alt}
          className="max-h-[84vh] max-w-[90vw] object-contain"
        />
        <p className="max-w-[90vw] truncate px-2 pt-2 text-xs font-medium">{alt}</p>
      </div>
    </div>
  );
}

/* ── Compact Source Card Component ────────────── */
function CompactSourceCard({ source, onOpen }: { source: Source; onOpen: () => void }) {
  const slidesStr = source.slides && source.slides.length > 0
    ? `Slides: ${source.slides.join(', ')}`
    : (source.slide_number ? `Slide ${source.slide_number}` : '');

  const pagesStr = source.pages && source.pages.length > 0
    ? `Pages: ${source.pages.join(', ')}`
    : (source.page ? `Page ${source.page}` : '');

  const locationInfo = slidesStr || pagesStr || (source.section ? `Section: ${source.section}` : '');

  return (
    <div className="px-3 py-2.5 space-y-1.5 bg-[#F9F8F5] hover:bg-white transition-colors">
      {/* Filename row + Open Source button */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 min-w-0">
          <FileText className="w-3.5 h-3.5 text-[#DB4A2B] shrink-0" />
          <p className="font-mono text-xs font-bold text-[#1E1E1E] truncate max-w-[180px] sm:max-w-[260px]" title={source.file_name}>
            {source.file_name}
          </p>
        </div>
        <button
          onClick={onOpen}
          className="flex items-center gap-1 bg-[#1E1E1E] text-white hover:bg-[#DB4A2B] text-[10px] font-mono font-bold px-2 py-0.5 transition-colors shrink-0 whitespace-nowrap"
        >
          <span>Open Source</span>
          <ExternalLink className="w-2.5 h-2.5" />
        </button>
      </div>

      {/* Location info */}
      {locationInfo && (
        <p className="font-mono text-[10px] text-[#DB4A2B] font-bold">{locationInfo}</p>
      )}

      {/* Snippet — max 3 lines, scrollable */}
      {source.snippet && (
        <p className="font-mono text-[10px] text-gray-700 bg-white px-2 py-1.5 border border-[#1E1E1E]/20 line-clamp-3 leading-relaxed">
          "{source.snippet}"
        </p>
      )}
    </div>
  );
}

/* ── Typing Indicator ────────────────────────── */
function TypingIndicator({ model }: { model: string }) {
  return (
    <div className="flex gap-3 slide-up">
      <div className="bg-white border-2 border-[#1E1E1E] shadow-[3px_3px_0px_#1E1E1E] px-4 py-3">
        <div className="flex items-center gap-2">
          <div className="flex gap-1">
            <div className="w-2 h-2 bg-[#DB4A2B] typing-dot" />
            <div className="w-2 h-2 bg-[#DB4A2B] typing-dot" />
            <div className="w-2 h-2 bg-[#DB4A2B] typing-dot" />
          </div>
          <span className="font-mono text-[10px] font-bold text-[#1E1E1E] uppercase">{model} is reasoning...</span>
        </div>
      </div>
    </div>
  );
}
