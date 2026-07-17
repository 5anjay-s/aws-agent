import { useState, useEffect, useCallback } from 'react';
import { apiClient } from '../api/client';
import type { Hackathon, HackathonFilters } from '../api/types';

const PLATFORMS = ['devpost', 'devfolio', 'mlh', 'unstop', 'hackerearth'];
const STATUSES = ['upcoming', 'active', 'ended'];

/**
 * Hackathon List page.
 * Displays hackathons with filtering by platform, status, and date range.
 * Includes text search and NL search inputs.
 */
function HackathonList() {
  const [hackathons, setHackathons] = useState<Hackathon[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Filter state
  const [platform, setPlatform] = useState('');
  const [status, setStatus] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');

  // Search state
  const [searchTerm, setSearchTerm] = useState('');
  const [nlQuery, setNlQuery] = useState('');

  const fetchHackathons = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const filters: HackathonFilters = {};
      if (platform) filters.platform = platform;
      if (status) filters.status = status;
      if (dateFrom) filters.date_from = dateFrom;
      if (dateTo) filters.date_to = dateTo;

      const data = await apiClient.listHackathons(filters);
      setHackathons(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load hackathons');
    } finally {
      setLoading(false);
    }
  }, [platform, status, dateFrom, dateTo]);

  useEffect(() => {
    fetchHackathons();
  }, [fetchHackathons]);

  const handleTextSearch = async () => {
    if (!searchTerm.trim()) {
      fetchHackathons();
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const data = await apiClient.searchHackathons(searchTerm.trim());
      setHackathons(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Search failed');
    } finally {
      setLoading(false);
    }
  };

  const handleNlSearch = async () => {
    if (!nlQuery.trim()) return;
    setLoading(true);
    setError(null);
    try {
      const data = await apiClient.nlSearch(nlQuery.trim());
      setHackathons(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'NL search failed');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div>
      <h2>Hackathons</h2>

      {/* Filters Section */}
      <div style={{ marginBottom: '1rem', display: 'flex', gap: '0.5rem', flexWrap: 'wrap', alignItems: 'flex-end' }}>
        <label>
          Platform
          <select
            value={platform}
            onChange={(e) => setPlatform(e.target.value)}
            style={{ display: 'block', marginTop: '0.25rem' }}
          >
            <option value="">All</option>
            {PLATFORMS.map((p) => (
              <option key={p} value={p}>{p}</option>
            ))}
          </select>
        </label>

        <label>
          Status
          <select
            value={status}
            onChange={(e) => setStatus(e.target.value)}
            style={{ display: 'block', marginTop: '0.25rem' }}
          >
            <option value="">All</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
        </label>

        <label>
          From
          <input
            type="date"
            value={dateFrom}
            onChange={(e) => setDateFrom(e.target.value)}
            style={{ display: 'block', marginTop: '0.25rem' }}
          />
        </label>

        <label>
          To
          <input
            type="date"
            value={dateTo}
            onChange={(e) => setDateTo(e.target.value)}
            style={{ display: 'block', marginTop: '0.25rem' }}
          />
        </label>
      </div>

      {/* Text Search */}
      <div style={{ marginBottom: '1rem', display: 'flex', gap: '0.5rem', alignItems: 'flex-end' }}>
        <label>
          Text Search
          <input
            type="text"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && handleTextSearch()}
            placeholder="Search by title or description..."
            style={{ display: 'block', marginTop: '0.25rem', width: '250px' }}
          />
        </label>
        <button onClick={handleTextSearch}>Search</button>
      </div>

      {/* NL Search */}
      <div style={{ marginBottom: '1rem', display: 'flex', gap: '0.5rem', alignItems: 'flex-end' }}>
        <label>
          Natural Language Search
          <input
            type="text"
            value={nlQuery}
            onChange={(e) => setNlQuery(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && handleNlSearch()}
            placeholder="e.g. 'AI hackathons happening next month'"
            style={{ display: 'block', marginTop: '0.25rem', width: '300px' }}
          />
        </label>
        <button onClick={handleNlSearch}>NL Search</button>
      </div>

      {/* Error */}
      {error && (
        <div style={{ color: 'red', marginBottom: '1rem' }}>{error}</div>
      )}

      {/* Loading */}
      {loading && <p>Loading...</p>}

      {/* Results Table */}
      {!loading && (
        <table style={{ width: '100%', borderCollapse: 'collapse' }}>
          <thead>
            <tr style={{ borderBottom: '2px solid #ccc', textAlign: 'left' }}>
              <th style={{ padding: '0.5rem' }}>Title</th>
              <th style={{ padding: '0.5rem' }}>Organizer</th>
              <th style={{ padding: '0.5rem' }}>Platform</th>
              <th style={{ padding: '0.5rem' }}>Deadline</th>
              <th style={{ padding: '0.5rem' }}>Priority</th>
              <th style={{ padding: '0.5rem' }}>Status</th>
            </tr>
          </thead>
          <tbody>
            {hackathons.length === 0 ? (
              <tr>
                <td colSpan={6} style={{ padding: '1rem', textAlign: 'center' }}>
                  No hackathons found.
                </td>
              </tr>
            ) : (
              hackathons.map((h) => (
                <tr key={h.id} style={{ borderBottom: '1px solid #eee' }}>
                  <td style={{ padding: '0.5rem' }}>{h.title}</td>
                  <td style={{ padding: '0.5rem' }}>{h.organizer}</td>
                  <td style={{ padding: '0.5rem' }}>{h.source_platforms.join(', ')}</td>
                  <td style={{ padding: '0.5rem' }}>{new Date(h.deadline).toLocaleDateString()}</td>
                  <td style={{ padding: '0.5rem' }}>{h.priority_score ?? '—'}</td>
                  <td style={{ padding: '0.5rem' }}>
                    <StatusBadge status={h.status} />
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      )}
    </div>
  );
}

function StatusBadge({ status }: { status: string }) {
  const colors: Record<string, string> = {
    upcoming: '#2563eb',
    active: '#16a34a',
    ended: '#6b7280',
  };
  return (
    <span
      style={{
        padding: '0.2rem 0.5rem',
        borderRadius: '4px',
        backgroundColor: colors[status] || '#6b7280',
        color: '#fff',
        fontSize: '0.85rem',
      }}
    >
      {status}
    </span>
  );
}

export default HackathonList;
