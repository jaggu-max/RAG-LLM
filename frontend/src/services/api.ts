/* API service — Axios client for backend communication */

import axios from 'axios';
import type {
  ChatRequest, ChatResponse, DocumentListResponse, DocumentItem, DocumentBatchUploadResponse,
  HealthStatus, ModelsResponse, StatsData, Conversation,
  ImageEngineStatus, ImageGenerationHistoryResponse, ImageGenerationJob,
  ImageGenerationRequest, ChatAttachment,
} from '../types';

const API_BASE = import.meta.env.VITE_API_URL || 'http://localhost:8000/api';

const api = axios.create({
  baseURL: API_BASE,
  timeout: 120000,
  headers: { 'Content-Type': 'application/json' },
});

// ── Chat ────────────────────────────────────────
export const sendChat = async (req: ChatRequest): Promise<ChatResponse> => {
  const { data } = await api.post<ChatResponse>('/chat', req, { timeout: 250000 });
  return data;
};

export const streamChat = (req: ChatRequest): EventSource | null => {
  // Use fetch for SSE since axios doesn't support it natively
  return null; // We'll use fetch-based streaming in the hook
};

export const uploadChatAttachment = async (
  file: File,
  conversationId?: string
): Promise<{ conversation_id: string; attachment: ChatAttachment }> => {
  const formData = new FormData();
  formData.append('file', file);
  if (conversationId) formData.append('conversation_id', conversationId);
  const { data } = await api.post<{ conversation_id: string; attachment: ChatAttachment }>(
    '/chat/attachments',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    }
  );
  return data;
};

export const deleteChatAttachment = async (
  attachmentId: string,
  conversationId: string
): Promise<void> => {
  await api.delete(`/chat/attachments/${encodeURIComponent(attachmentId)}`, {
    params: { conversation_id: conversationId },
  });
};

export const getChatAttachmentUrl = (attachmentId: string): string =>
  `${API_BASE}/chat/attachments/${encodeURIComponent(attachmentId)}/file`;

// ── Documents ───────────────────────────────────
export const getDocuments = async (): Promise<DocumentListResponse> => {
  const { data } = await api.get<DocumentListResponse>('/documents');
  return data;
};

export const getDocument = async (id: string): Promise<DocumentItem> => {
  const { data } = await api.get<DocumentItem>(`/documents/${id}`);
  return data;
};

export const getDocumentContent = async (id: string): Promise<{
  id: string;
  filename: string;
  file_type: string;
  size_bytes: number;
  chunks_count: number;
  status: string;
  full_text: string;
  chunks: Array<{ chunk_id: string; text: string }>;
}> => {
  const { data } = await api.get(`/documents/${id}/content`);
  return data;
};

export const uploadDocument = async (
  file: File,
  onProgress?: (percent: number) => void
): Promise<{ message: string; document_id: string; filename: string }> => {
  const formData = new FormData();
  formData.append('file', file);
  const { data } = await api.post('/documents/upload', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 600000,
    onUploadProgress: (progressEvent) => {
      if (progressEvent.total) {
        const percent = Math.round((progressEvent.loaded * 100) / progressEvent.total);
        onProgress?.(percent);
      }
    },
  });
  return data;
};

export const uploadDocuments = async (
  files: File[],
  onProgress?: (percent: number) => void
): Promise<DocumentBatchUploadResponse> => {
  const formData = new FormData();
  files.forEach(file => formData.append('files', file));
  const { data } = await api.post<DocumentBatchUploadResponse>('/documents/upload/batch', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 600000,
    onUploadProgress: (progressEvent) => {
      if (progressEvent.total) {
        onProgress?.(Math.round((progressEvent.loaded * 100) / progressEvent.total));
      }
    },
  });
  return data;
};

export const deleteDocument = async (id: string): Promise<void> => {
  await api.delete(`/documents/${id}`);
};

export const reindexDocument = async (id: string): Promise<void> => {
  await api.post(`/documents/${id}/reindex`);
};

export const reindexAll = async (): Promise<{ message: string; documents_processed: number }> => {
  const { data } = await api.post('/reindex');
  return data;
};

// Preview metadata request cache/deduplication map
const previewRequestMap = new Map<string, Promise<any>>();

export const getDocPreviewMetadata = async (id: string): Promise<{
  document_id: string;
  filename: string;
  file_type: string;
  status: string;
  page_count: number;
  preview_type: string;
  has_pdf: boolean;
  has_images: boolean;
}> => {
  if (previewRequestMap.has(id)) {
    return previewRequestMap.get(id)!;
  }
  const req = api.get(`/documents/${id}/preview`).then(res => res.data).finally(() => {
    previewRequestMap.delete(id);
  });
  previewRequestMap.set(id, req);
  return req;
};

export const downloadOriginalDoc = (id: string, filename: string) => {
  const downloadUrl = `${API_BASE}/documents/${id}/download`;
  const a = document.createElement('a');
  a.href = downloadUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
};

// ── Health ──────────────────────────────────────
export const getHealth = async (): Promise<HealthStatus> => {
  const { data } = await api.get<HealthStatus>('/health');
  return data;
};

// ── Local image generation ────────────────────────────
export const getImageEngineStatus = async (): Promise<ImageEngineStatus> => {
  const { data } = await api.get<ImageEngineStatus>('/images/status');
  return data;
};

export const generateImage = async (
  request: ImageGenerationRequest
): Promise<ImageGenerationJob> => {
  const { data } = await api.post<ImageGenerationJob>('/images/generate', request);
  return data;
};

export const getImageGenerationJob = async (imageId: string): Promise<ImageGenerationJob> => {
  const { data } = await api.get<ImageGenerationJob>(`/images/${encodeURIComponent(imageId)}`);
  return data;
};

export const getImageGenerationHistory = async (
  conversationId?: string
): Promise<ImageGenerationHistoryResponse> => {
  const { data } = await api.get<ImageGenerationHistoryResponse>('/images/history', {
    params: conversationId ? { conversation_id: conversationId } : undefined,
  });
  return data;
};

export const getGeneratedImageUrl = (imageId: string): string =>
  `${API_BASE}/images/${encodeURIComponent(imageId)}/file`;

export const getGeneratedImageDownloadUrl = (imageId: string): string =>
  `${API_BASE}/images/${encodeURIComponent(imageId)}/download`;

// ── Models ──────────────────────────────────────
export const getModels = async (): Promise<ModelsResponse> => {
  const { data } = await api.get<ModelsResponse>('/models');
  return data;
};

export const testGeminiKey = async (apiKey?: string): Promise<{ status: string; message: string; valid: boolean }> => {
  const { data } = await api.post('/models/test-gemini-key', { api_key: apiKey });
  return data;
};

export const saveGeminiKey = async (apiKey: string): Promise<{ status: string; message: string; valid: boolean }> => {
  const { data } = await api.post('/models/save-gemini-key', { api_key: apiKey });
  return data;
};


// ── Stats ───────────────────────────────────────
export const getStats = async (): Promise<StatsData> => {
  const { data } = await api.get<StatsData>('/stats');
  return data;
};

// ── Conversations ────────────────────────────────
export const getConversations = async (): Promise<{ conversations: Conversation[] }> => {
  const { data } = await api.get<{ conversations: Conversation[] }>('/conversations');
  return data;
};

export const createConversation = async (title: string = 'New Conversation'): Promise<Conversation> => {
  const { data } = await api.post<Conversation>('/conversations', { title });
  return data;
};

export const getConversation = async (id: string): Promise<Conversation> => {
  const { data } = await api.get<Conversation>(`/conversations/${id}`);
  return data;
};

export const deleteConversation = async (id: string): Promise<{ status: string; id: string }> => {
  const { data } = await api.delete<{ status: string; id: string }>(`/conversations/${id}`);
  return data;
};

export { API_BASE };
export default api;
