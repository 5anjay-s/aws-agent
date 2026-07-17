/**
 * JWT token management for Cognito authentication.
 * Tokens are stored in localStorage and attached to API requests.
 */

const TOKEN_KEY = 'hackops_id_token';
const ACCESS_TOKEN_KEY = 'hackops_access_token';
const REFRESH_TOKEN_KEY = 'hackops_refresh_token';

export interface TokenSet {
  idToken: string;
  accessToken: string;
  refreshToken?: string;
}

/**
 * Store tokens after successful authentication.
 */
export function storeTokens(tokens: TokenSet): void {
  localStorage.setItem(TOKEN_KEY, tokens.idToken);
  localStorage.setItem(ACCESS_TOKEN_KEY, tokens.accessToken);
  if (tokens.refreshToken) {
    localStorage.setItem(REFRESH_TOKEN_KEY, tokens.refreshToken);
  }
}

/**
 * Retrieve the current ID token (used for API Authorization header).
 */
export function getIdToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

/**
 * Retrieve the current access token.
 */
export function getAccessToken(): string | null {
  return localStorage.getItem(ACCESS_TOKEN_KEY);
}

/**
 * Retrieve the current refresh token.
 */
export function getRefreshToken(): string | null {
  return localStorage.getItem(REFRESH_TOKEN_KEY);
}

/**
 * Clear all stored tokens (on logout).
 */
export function clearTokens(): void {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(ACCESS_TOKEN_KEY);
  localStorage.removeItem(REFRESH_TOKEN_KEY);
}

/**
 * Check if the stored ID token is expired.
 * Returns true if token is missing or expired.
 */
export function isTokenExpired(): boolean {
  const token = getIdToken();
  if (!token) return true;

  try {
    const payload = JSON.parse(atob(token.split('.')[1]));
    const expiresAt = payload.exp * 1000; // Convert to milliseconds
    return Date.now() >= expiresAt;
  } catch {
    return true;
  }
}
