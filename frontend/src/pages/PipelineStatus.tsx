import { useState, useEffect } from 'react';
import { apiClient } from '../api/client';
import type { PipelineExecution } from '../api/types';

/**
 * Pipeline Status page.
 * Shows execution history with per-platform success/failure status.
 * Includes a "Run Discovery Now" button to trigger the pipeline.
 */
function PipelineStatus() {
  const [executions, setExecutions] = useState<PipelineExecution[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [triggering, setTriggering] = useState(false);
  const [triggerMessage, setTriggerMessage] = useState<string | null>(null);

  const fetchStatus = async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiClient.getPipelineStatus();
      setExecutions(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load pipeline status');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchStatus();
  }, []);

  const handleTrigger = async () => {
    setTriggering(true);
    setTriggerMessage(null);
    try {
      const result = await apiClient.triggerPipeline();
      setTriggerMessage(`Pipeline triggered. Execution ID: ${result.execution_id}`);
      // Refresh the status list after a brief delay
      setTimeout(fetchStatus, 2000);
    } catch (err) {
      setTriggerMessage(err instanceof Error ? err.message : 'Failed to trigger pipeline');
    } finally {
      setTriggering(false);
    }
  };

  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', gap: '1rem', marginBottom: '1rem' }}>
        <h2 style={{ margin: 0 }}>Pipeline Status</h2>
        <button
          onClick={handleTrigger}
          disabled={triggering}
          style={{
            padding: '0.5rem 1rem',
            backgroundColor: '#2563eb',
            color: '#fff',
            border: 'none',
            borderRadius: '4px',
            cursor: triggering ? 'not-allowed' : 'pointer',
            opacity: triggering ? 0.7 : 1,
          }}
        >
          {triggering ? 'Triggering...' : 'Run Discovery Now'}
        </button>
      </div>

      {triggerMessage && (
        <div style={{ marginBottom: '1rem', padding: '0.5rem', background: '#f0f9ff', border: '1px solid #bfdbfe', borderRadius: '4px' }}>
          {triggerMessage}
        </div>
      )}

      {error && <div style={{ color: 'red', marginBottom: '1rem' }}>{error}</div>}
      {loading && <p>Loading...</p>}

      {!loading && (
        <table style={{ width: '100%', borderCollapse: 'collapse' }}>
          <thead>
            <tr style={{ borderBottom: '2px solid #ccc', textAlign: 'left' }}>
              <th style={{ padding: '0.5rem' }}>Status</th>
              <th style={{ padding: '0.5rem' }}>Trigger</th>
              <th style={{ padding: '0.5rem' }}>Started</th>
              <th style={{ padding: '0.5rem' }}>Completed</th>
              <th style={{ padding: '0.5rem' }}>Platform Results</th>
            </tr>
          </thead>
          <tbody>
            {executions.length === 0 ? (
              <tr>
                <td colSpan={5} style={{ padding: '1rem', textAlign: 'center' }}>
                  No pipeline executions found.
                </td>
              </tr>
            ) : (
              executions.map((exec) => (
                <tr key={exec.execution_id} style={{ borderBottom: '1px solid #eee' }}>
                  <td style={{ padding: '0.5rem' }}>
                    <ExecutionStatusBadge status={exec.status} />
                  </td>
                  <td style={{ padding: '0.5rem' }}>{exec.trigger}</td>
                  <td style={{ padding: '0.5rem' }}>{new Date(exec.started_at).toLocaleString()}</td>
                  <td style={{ padding: '0.5rem' }}>
                    {exec.completed_at ? new Date(exec.completed_at).toLocaleString() : '—'}
                  </td>
                  <td style={{ padding: '0.5rem' }}>
                    <PlatformResults results={exec.platform_results} />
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

function ExecutionStatusBadge({ status }: { status: string }) {
  const styles: Record<string, { bg: string; color: string }> = {
    success: { bg: '#16a34a', color: '#fff' },
    failure: { bg: '#dc2626', color: '#fff' },
    partial_failure: { bg: '#ca8a04', color: '#fff' },
    running: { bg: '#eab308', color: '#000' },
  };
  const style = styles[status] || styles.running;

  return (
    <span
      style={{
        padding: '0.2rem 0.5rem',
        borderRadius: '4px',
        backgroundColor: style.bg,
        color: style.color,
        fontSize: '0.85rem',
      }}
    >
      {status}
    </span>
  );
}

function PlatformResults({ results }: { results: Record<string, { platform: string; status: string; records_found: number; error_message?: string }> }) {
  const entries = Object.entries(results);
  if (entries.length === 0) return <span>—</span>;

  return (
    <div style={{ display: 'flex', gap: '0.25rem', flexWrap: 'wrap' }}>
      {entries.map(([key, result]) => (
        <span
          key={key}
          title={result.error_message || `${result.records_found} records`}
          style={{
            padding: '0.15rem 0.4rem',
            borderRadius: '3px',
            fontSize: '0.75rem',
            backgroundColor: result.status === 'success' ? '#dcfce7' : '#fef2f2',
            color: result.status === 'success' ? '#166534' : '#991b1b',
            border: `1px solid ${result.status === 'success' ? '#bbf7d0' : '#fecaca'}`,
          }}
        >
          {result.platform}: {result.status === 'success' ? `✓ ${result.records_found}` : '✗'}
        </span>
      ))}
    </div>
  );
}

export default PipelineStatus;
