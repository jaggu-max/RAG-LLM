import { useState, useEffect, useCallback } from 'react';
import { useDropzone } from 'react-dropzone';
import { Upload, FileText, Trash2, RefreshCw, Database, CheckCircle2, AlertCircle, Loader2, Eye, X } from 'lucide-react';
import { getDocuments, uploadDocuments, deleteDocument, reindexDocument, reindexAll, getDocumentContent } from '../services/api';
import DocumentViewerModal from '../components/DocumentViewerModal';
import type { DocumentItem } from '../types';
import axios from 'axios';

interface DocumentPreviewData {
  id: string;
  filename: string;
  file_type: string;
  size_bytes: number;
  chunks_count: number;
  status: string;
  full_text: string;
  chunks: Array<{ chunk_id: string; text: string }>;
}

interface UploadItemState {
  filename: string;
  documentId?: string;
  percent: number;
  status: 'uploading' | 'pending' | 'processing' | 'indexed' | 'failed';
  errorMsg?: string;
}

export default function KnowledgeBasePage() {
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [reindexingId, setReindexingId] = useState<string | null>(null);
  const [reindexingAll, setReindexingAllState] = useState(false);
  const [previewDoc, setPreviewDoc] = useState<DocumentPreviewData | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [activeTab, setActiveTab] = useState<'document' | 'chunks' | 'full'>('document');

  const [uploadStates, setUploadStates] = useState<UploadItemState[]>([]);

  const fetchDocs = useCallback(async () => {
    try {
      const res = await getDocuments();
      setDocuments(res.documents);
      setUploadStates(current => {
        let changed = false;
        const next = current.map(item => {
          if (!item.documentId) return item;
          const doc = res.documents.find(candidate => candidate.id === item.documentId);
          if (!doc) return item;
          const status = doc.status;
          const percent = status === 'failed' ? 0 : 100;
          const errorMsg = doc.error_message || undefined;
          if (item.status === status && item.percent === percent && item.errorMsg === errorMsg) {
            return item;
          }
          changed = true;
          return { ...item, percent, status, errorMsg };
        });
        return changed ? next : current;
      });
    } catch (e) {
      console.error('Failed to fetch documents:', e);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void fetchDocs(); }, [fetchDocs]);

  const onDrop = useCallback(async (acceptedFiles: File[]) => {
    if (!acceptedFiles.length) return;
    setUploading(true);
    setUploadStates(acceptedFiles.map(file => ({
      filename: file.name,
      percent: 0,
      status: 'uploading',
    })));
    try {
      const response = await uploadDocuments(acceptedFiles, percent => {
        setUploadStates(current => current.map(item => ({
          ...item,
          percent,
        })));
      });
      setUploadStates(response.documents.map(item => ({
        filename: item.filename,
        documentId: item.document_id || undefined,
        percent: item.status === 'failed' ? 0 : 100,
        status: item.status,
        errorMsg: item.error_message || undefined,
      })));
      await fetchDocs();
    } catch (error: unknown) {
      console.error('Batch upload failed:', error);
      const message = axios.isAxiosError(error)
        ? error.response?.data?.detail || error.message
        : error instanceof Error ? error.message : 'Upload failed.';
      setUploadStates(acceptedFiles.map(file => ({
        filename: file.name,
        percent: 0,
        status: 'failed',
        errorMsg: String(message),
      })));
    } finally {
      setUploading(false);
    }
  }, [fetchDocs]);

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop,
    disabled: uploading,
    accept: {
      'application/pdf': ['.pdf'],
      'application/msword': ['.doc'],
      'application/vnd.openxmlformats-officedocument.wordprocessingml.document': ['.docx'],
      'application/vnd.ms-powerpoint': ['.ppt'],
      'application/vnd.openxmlformats-officedocument.presentationml.presentation': ['.pptx'],
      'application/vnd.ms-excel': ['.xls'],
      'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': ['.xlsx'],
      'text/plain': ['.txt'],
      'text/markdown': ['.md'],
      'text/rtf': ['.rtf'],
      'text/csv': ['.csv'],
      'text/html': ['.html', '.htm'],
      'application/json': ['.json'],
      'image/png': ['.png'],
      'image/jpeg': ['.jpg', '.jpeg'],
      'image/webp': ['.webp'],
    },
    onDropRejected: rejected => setUploadStates(rejected.map(({ file, errors }) => ({
      filename: file.name,
      percent: 0,
      status: 'failed',
      errorMsg: errors.map(error => error.message).join(' '),
    }))),
  });

  useEffect(() => {
    if (!documents.some(doc => doc.status === 'pending' || doc.status === 'processing')) return;
    const timer = window.setInterval(() => { void fetchDocs(); }, 1500);
    return () => window.clearInterval(timer);
  }, [documents, fetchDocs]);

  const [deletingId, setDeletingId] = useState<string | null>(null);

  const handleDelete = async (id: string) => {
    setDeletingId(id);
    setDocuments(prev => prev.filter(d => d.id !== id));
    try {
      await deleteDocument(id);
    } catch (e) {
      console.error('Failed to delete document:', e);
    } finally {
      setDeletingId(null);
      await fetchDocs();
    }
  };

  const handleReindex = async (id: string) => {
    setReindexingId(id);
    try {
      await reindexDocument(id);
      await fetchDocs();
    } catch (e) {
      console.error('Failed to reindex document:', e);
    } finally {
      setReindexingId(null);
    }
  };

  const handleReindexAll = async () => {
    setReindexingAllState(true);
    try {
      await reindexAll();
      await fetchDocs();
    } catch (e) {
      console.error('Failed to reindex all:', e);
    } finally {
      setReindexingAllState(false);
    }
  };

  const handleView = async (id: string) => {
    setPreviewLoading(true);
    try {
      const data = await getDocumentContent(id);
      setPreviewDoc(data);
    } catch (e) {
      console.error('Failed to load document content:', e);
      alert('Failed to load document content.');
    } finally {
      setPreviewLoading(false);
    }
  };

  const totalChunks = documents.reduce((s, d) => s + d.chunks, 0);
  const indexed = documents.filter(d => d.status === 'indexed').length;
  const processing = documents.filter(d => d.status === 'processing' || d.status === 'pending').length;
  const failed = documents.filter(d => d.status === 'failed').length;

  const formatSize = (bytes: number) => {
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1048576) return (bytes / 1024).toFixed(1) + ' KB';
    return (bytes / 1048576).toFixed(1) + ' MB';
  };

  return (
    <div className="flex-1 overflow-y-auto px-6 py-6 bg-[#E4E2DD] text-[#1E1E1E] slide-up">
      <div className="max-w-5xl mx-auto">
        {/* Header */}
        <div className="flex items-center justify-between mb-6 pb-4 border-b-2 border-[#1E1E1E]">
          <div>
            <span className="font-mono text-xs font-bold uppercase tracking-widest text-white bg-[#1E1E1E] px-2 py-0.5 border border-[#1E1E1E]">REPOSITORY</span>
            <h1 className="font-display text-2xl font-bold tracking-tight text-[#1E1E1E] mt-1">Knowledge Base</h1>
            <p className="font-sans text-xs font-medium text-[#1E1E1E]/70">Manage dataset documents and indexed vector embeddings</p>
          </div>
          <button onClick={handleReindexAll}
                  disabled={reindexingAll}
                  className="btn-secondary text-xs uppercase tracking-wider flex items-center gap-2 disabled:opacity-50">
            <RefreshCw className={`w-3.5 h-3.5 ${reindexingAll ? 'animate-spin' : ''}`} />
            {reindexingAll ? 'Reindexing All...' : 'Reindex All'}
          </button>
        </div>

        {/* Stats */}
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3 mb-6">
          {[
            { label: 'Total', value: documents.length, icon: Database, bg: 'bg-[#DB4A2B] text-white' },
            { label: 'Indexed', value: indexed, icon: CheckCircle2, bg: 'bg-white text-[#1E1E1E]' },
            { label: 'Processing', value: processing, icon: Loader2, bg: 'bg-[#F8A348] text-[#1E1E1E]' },
            { label: 'Failed', value: failed, icon: AlertCircle, bg: 'bg-[#FF89A9] text-[#1E1E1E]' },
            { label: 'Chunks', value: totalChunks, icon: FileText, bg: 'bg-[#1E1E1E] text-[#E4E2DD]' },
          ].map(({ label, value, icon: Icon, bg }) => (
            <div key={label} className={`${bg} border-2 border-[#1E1E1E] shadow-[4px_4px_0px_#1E1E1E] p-4`}>
              <div className="flex items-center gap-2 mb-1">
                <Icon className="w-4 h-4 flex-shrink-0" />
                <span className="font-mono text-[10px] font-bold uppercase tracking-wider">{label}</span>
              </div>
              <p className="font-display text-2xl font-bold leading-none">{value}</p>
            </div>
          ))}
        </div>

        {/* Upload Zone */}
        <div {...getRootProps()}
             className={`bg-white border-2 border-dashed border-[#1E1E1E] shadow-[4px_4px_0px_#1E1E1E]
               p-8 text-center cursor-pointer transition-all duration-200 mb-6 hover:shadow-[6px_6px_0px_#DB4A2B]
               ${isDragActive ? 'bg-[#DB4A2B]/10 border-solid border-[#DB4A2B]' : ''}`}>
          <input {...getInputProps()} />
          <Upload className={`w-10 h-10 mx-auto mb-3 ${isDragActive ? 'text-[#DB4A2B]' : 'text-[#1E1E1E]'}`} />
          {uploading ? (
            <p className="font-bold text-sm text-[#DB4A2B] uppercase">Processing upload...</p>
          ) : isDragActive ? (
            <p className="font-bold text-sm text-[#DB4A2B] uppercase">Drop files here</p>
          ) : (
            <>
              <p className="font-display text-base font-bold text-[#1E1E1E] mb-1 uppercase tracking-tight">Drag & Drop files here</p>
              <p className="font-mono text-xs text-[#1E1E1E]/70">or click to browse • PDF, DOC/DOCX, PPT/PPTX, XLS/XLSX, TXT, RTF, CSV, MD, HTML, JSON, JPG, PNG, WEBP</p>
            </>
          )}
        </div>

        {/* Upload Progress Indicator */}
        {uploadStates.length > 0 && (
          <div className="space-y-3 mb-6">
            {uploadStates.map((item, index) => (
              <div key={`${item.documentId || item.filename}-${index}`} className="bg-white border-2 border-[#1E1E1E] shadow-[4px_4px_0px_#1E1E1E] p-4">
                <div className="flex items-center justify-between gap-3 font-mono text-xs font-bold mb-2">
                  <span className="truncate text-[#1E1E1E]">{item.filename}</span>
                  <span className={`shrink-0 uppercase ${item.status === 'failed' ? 'text-red-600' : 'text-[#DB4A2B]'}`}>
                    {item.status === 'uploading' && `Uploading ${item.percent}%`}
                    {item.status === 'pending' && 'Queued'}
                    {item.status === 'processing' && 'Processing'}
                    {item.status === 'indexed' && 'Indexed'}
                    {item.status === 'failed' && 'Failed'}
                  </span>
                </div>
                <div className="w-full bg-[#E4E2DD] border border-[#1E1E1E] h-3 overflow-hidden">
                  <div
                    className={`h-full transition-all duration-300 ${item.status === 'failed' ? 'bg-red-600' : 'bg-[#DB4A2B]'} ${item.status === 'processing' ? 'animate-pulse' : ''}`}
                    style={{ width: `${item.percent}%` }}
                  />
                </div>
                {item.errorMsg && <p className="mt-2 text-xs text-red-700">{item.errorMsg}</p>}
              </div>
            ))}
          </div>
        )}

        {/* Document Table */}
        {loading ? (
          <div className="text-center py-12 font-mono text-sm font-bold text-[#1E1E1E]/60 uppercase">Loading documents...</div>
        ) : documents.length === 0 ? (
          <div className="bg-white border-2 border-[#1E1E1E] shadow-[4px_4px_0px_#1E1E1E] text-center py-12 p-6">
            <Database className="w-12 h-12 mx-auto mb-3 text-[#DB4A2B]" />
            <p className="font-display text-lg font-bold uppercase text-[#1E1E1E]">No documents in knowledge base</p>
            <p className="font-sans text-xs font-medium text-[#1E1E1E]/70 mt-1">Upload files above or drop them into <code className="bg-[#E4E2DD] px-1 font-mono">backend/dataset/</code></p>
          </div>
        ) : (
          <div className="bg-white border-2 border-[#1E1E1E] shadow-[6px_6px_0px_#1E1E1E] overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="bg-[#1E1E1E] text-[#E4E2DD] font-mono text-xs uppercase tracking-wider">
                    <th className="px-4 py-3 border-r border-white/20 font-bold">File</th>
                    <th className="px-4 py-3 border-r border-white/20 font-bold">Type</th>
                    <th className="px-4 py-3 border-r border-white/20 font-bold hidden sm:table-cell">Size</th>
                    <th className="px-4 py-3 border-r border-white/20 font-bold hidden md:table-cell">Chunks</th>
                    <th className="px-4 py-3 border-r border-white/20 font-bold">Status</th>
                    <th className="px-4 py-3 border-r border-white/20 font-bold hidden lg:table-cell">Updated</th>
                    <th className="px-4 py-3 font-bold text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y-2 divide-[#1E1E1E] font-sans text-xs">
                  {documents.map(doc => (
                    <tr key={doc.id} className="hover:bg-[#E4E2DD]/50 transition-colors">
                      <td className="px-4 py-3 border-r-2 border-[#1E1E1E]">
                        <div className="flex items-center gap-2">
                          <FileText className="w-4 h-4 flex-shrink-0 text-[#DB4A2B]" />
                          <span className="font-bold text-[#1E1E1E] truncate max-w-[200px]">{doc.filename}</span>
                        </div>
                      </td>
                      <td className="px-4 py-3 border-r-2 border-[#1E1E1E] font-mono uppercase font-bold text-[10px]">
                        {doc.file_type}
                      </td>
                      <td className="px-4 py-3 border-r-2 border-[#1E1E1E] hidden sm:table-cell font-mono text-xs">{formatSize(doc.size_bytes)}</td>
                      <td className="px-4 py-3 border-r-2 border-[#1E1E1E] hidden md:table-cell font-bold">{doc.chunks}</td>
                      <td className="px-4 py-3 border-r-2 border-[#1E1E1E]">
                        <StatusBadge status={doc.status} />
                        {doc.error_message && <p className="mt-1 max-w-[220px] text-[10px] text-red-700" title={doc.error_message}>{doc.error_message}</p>}
                      </td>
                      <td className="px-4 py-3 border-r-2 border-[#1E1E1E] hidden lg:table-cell font-mono text-[10px]">
                        {doc.updated_at ? new Date(doc.updated_at).toLocaleDateString() : '—'}
                      </td>
                      <td className="px-4 py-3 text-right">
                        <div className="flex items-center justify-end gap-1">
                          {/* Eye / View Button */}
                          <button onClick={() => handleView(doc.id)}
                                  disabled={previewLoading}
                                  className="p-1.5 border border-[#1E1E1E] bg-[#E4E2DD] hover:bg-[#1E1E1E] hover:text-white transition-colors" title="View document content" aria-label="View document content">
                            <Eye className="w-3.5 h-3.5" />
                          </button>
                          {/* Refresh / Reindex Button */}
                          <button onClick={() => handleReindex(doc.id)}
                                  disabled={reindexingId === doc.id}
                                  className="p-1.5 border border-[#1E1E1E] bg-[#E4E2DD] hover:bg-[#DB4A2B] hover:text-white transition-colors" title="Reindex document" aria-label="Reindex document">
                            <RefreshCw className={`w-3.5 h-3.5 ${reindexingId === doc.id ? 'animate-spin text-[#DB4A2B]' : ''}`} />
                          </button>
                          {/* Delete Button */}
                          <button onClick={() => handleDelete(doc.id)}
                                  disabled={deletingId === doc.id}
                                  className="p-1.5 border border-[#1E1E1E] bg-[#E4E2DD] hover:bg-red-600 hover:text-white transition-colors disabled:opacity-50" title="Delete document" aria-label="Delete document">
                            {deletingId === doc.id ? (
                              <Loader2 className="w-3.5 h-3.5 animate-spin text-red-600" />
                            ) : (
                              <Trash2 className="w-3.5 h-3.5" />
                            )}
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>

      {/* Document Preview Modal */}
      {previewDoc && (
        <DocumentViewerModal
          doc={previewDoc}
          onClose={() => setPreviewDoc(null)}
        />
      )}
    </div>
  );
}

function StatusBadge({ status }: { status: string }) {
  const styles: Record<string, string> = {
    indexed: 'bg-[#DB4A2B] text-white',
    processing: 'bg-[#F8A348] text-[#1E1E1E]',
    pending: 'bg-[#F8A348] text-[#1E1E1E]',
    failed: 'bg-[#FF89A9] text-[#1E1E1E]',
  };
  return (
    <span className={`inline-flex items-center px-2 py-0.5 border border-[#1E1E1E] font-mono text-[10px] font-bold uppercase ${styles[status] || styles.pending}`}>
      {status}
    </span>
  );
}
