import { getIdToken } from '../auth/tokens';
import type {
  Hackathon,
  PipelineExecution,
  AnalyticsData,
  HackathonFilters,
  NLSearchRequest,
} from './types';

const API_URL = import.meta.env.VITE_API_URL || '';

/**
 * Make an authenticated API request with the Cognito JWT token.
 */
async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = getIdToken();
  if (!token) {
    throw new Error('Not authenticated');
  }

  const response = await fetch(`${API_URL}${path}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${token}`,
      ...options.headers,
    },
  });

  if (!response.ok) {
    throw new Error(`API error: ${response.status} ${response.statusText}`);
  }

  return response.json();
}

/**
 * API client for the HackOps AI backend.
 */
export const apiClient = {
  /**
   * List hackathons with optional filters.
   */
  async listHackathons(filters?: HackathonFilters): Promise<Hackathon[]> {
    const params = new URLSearchParams();
    if (filters?.platform) params.set('platform', filters.platform);
    if (filters?.status) params.set('status', filters.status);
    if (filters?.date_from) params.set('date_from', filters.date_from);
    if (filters?.date_to) params.set('date_to', filters.date_to);

    const query = params.toString();
    return request<Hackathon[]>(`/hackathons${query ? `?${query}` : ''}`);
  },

  /**
   * Text search for hackathons by title/description.
   */
  async searchHackathons(term: string): Promise<Hackathon[]> {
    const params = new URLSearchParams({ q: term });
    return request<Hackathon[]>(`/hackathons/search?${params.toString()}`);
  },

  /**
   * Natural language search using Bedrock.
   */
  async nlSearch(query: string): Promise<Hackathon[]> {
    const body: NLSearchRequest = { query };
    return request<Hackathon[]>('/hackathons/nl-search', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  /**
   * Trigger the discovery pipeline manually.
   */
  async triggerPipeline(): Promise<{ execution_id: string }> {
    return request<{ execution_id: string }>('/pipeline/trigger', {
      method: 'POST',
    });
  },

  /**
   * Get pipeline execution statuses.
   */
  async getPipelineStatus(): Promise<PipelineExecution[]> {
    return request<PipelineExecution[]>('/pipeline/status');
  },

  /**
   * Get analytics data.
   */
  async getAnalytics(): Promise<AnalyticsData> {
    return request<AnalyticsData>('/analytics');
  },
};
