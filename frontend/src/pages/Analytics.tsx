import { useState, useEffect } from 'react';
import { apiClient } from '../api/client';
import type { AnalyticsData } from '../api/types';

/**
 * Analytics page.
 * Displays total hackathons, platform breakdown, and discovery trends.
 */
function Analytics() {
  const [analytics, setAnalytics] = useState<AnalyticsData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const fetchAnalytics = async () => {
      setLoading(true);
      setError(null);
      try {
        const data = await apiClient.getAnalytics();
        setAnalytics(data);
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Failed to load analytics');
      } finally {
        setLoading(false);
      }
    };
    fetchAnalytics();
  }, []);

  if (loading) return <p>Loading analytics...</p>;
  if (error) return <div style={{ color: 'red' }}>{error}</div>;
  if (!analytics) return <p>No analytics data available.</p>;

  const platformEntries = Object.entries(analytics.by_platform);
  const maxPlatformCount = Math.max(...platformEntries.map(([, count]) => count), 1);

  return (
    <div>
      <h2>Analytics</h2>

      {/* Totals */}
      <div style={{ marginBottom: '2rem', padding: '1rem', border: '1px solid #ccc', borderRadius: '8px', display: 'inline-block' }}>
        <h3 style={{ margin: '0 0 0.5rem 0' }}>Total Hackathons</h3>
        <p style={{ fontSize: '2rem', fontWeight: 'bold', margin: 0 }}>
          {analytics.total_hackathons}
        </p>
      </div>

      {/* Platform Breakdown */}
      <div style={{ marginBottom: '2rem' }}>
        <h3>Platform Breakdown</h3>
        {platformEntries.length === 0 ? (
          <p>No platform data yet.</p>
        ) : (
          <div style={{ maxWidth: '400px' }}>
            {platformEntries.map(([platform, count]) => (
              <div key={platform} style={{ marginBottom: '0.5rem' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '0.25rem' }}>
                  <span>{platform}</span>
                  <span>{count}</span>
                </div>
                <div style={{ background: '#e5e7eb', borderRadius: '4px', height: '20px' }}>
                  <div
                    style={{
                      background: '#2563eb',
                      borderRadius: '4px',
                      height: '100%',
                      width: `${(count / maxPlatformCount) * 100}%`,
                      transition: 'width 0.3s',
                    }}
                  />
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Discovery Trends */}
      <div>
        <h3>Discovery Trends</h3>
        {analytics.trends.length === 0 ? (
          <p>No trend data yet.</p>
        ) : (
          <table style={{ borderCollapse: 'collapse', width: '100%', maxWidth: '400px' }}>
            <thead>
              <tr style={{ borderBottom: '2px solid #ccc', textAlign: 'left' }}>
                <th style={{ padding: '0.5rem' }}>Date</th>
                <th style={{ padding: '0.5rem' }}>Discoveries</th>
              </tr>
            </thead>
            <tbody>
              {analytics.trends.map((point) => (
                <tr key={point.date} style={{ borderBottom: '1px solid #eee' }}>
                  <td style={{ padding: '0.5rem' }}>{point.date}</td>
                  <td style={{ padding: '0.5rem' }}>{point.count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

export default Analytics;
