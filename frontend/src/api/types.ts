/**
 * API response types matching the backend data models.
 */

export interface Hackathon {
  id: string;
  title: string;
  organizer: string;
  source_platforms: string[];
  source_urls: string[];
  deadline: string;
  start_date?: string;
  end_date?: string;
  description: string;
  prizes?: string;
  eligibility?: string;
  themes: string[];
  ai_summary?: string;
  difficulty?: 'easy' | 'medium' | 'hard';
  tech_stack: string[];
  priority_score?: number;
  status: 'upcoming' | 'active' | 'ended';
  created_at: string;
  updated_at: string;
}

export interface PipelineExecution {
  execution_id: string;
  started_at: string;
  completed_at?: string;
  status: 'success' | 'partial_failure' | 'failure';
  platform_results: Record<string, PlatformResult>;
  trigger: 'scheduled' | 'manual';
}

export interface PlatformResult {
  platform: string;
  status: 'success' | 'failure';
  records_found: number;
  error_message?: string;
}

export interface AnalyticsData {
  total_hackathons: number;
  by_platform: Record<string, number>;
  by_status: Record<string, number>;
  trends: TrendPoint[];
}

export interface TrendPoint {
  date: string;
  count: number;
}

export interface HackathonFilters {
  platform?: string;
  status?: string;
  date_from?: string;
  date_to?: string;
}

export interface NLSearchRequest {
  query: string;
}
