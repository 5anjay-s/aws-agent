import { useState, useEffect, useCallback } from 'react';
import { cognitoConfig, getLoginUrl, getLogoutUrl } from './config';
import { storeTokens, clearTokens, getIdToken, isTokenExpired } from './tokens';

interface AuthState {
  isAuthenticated: boolean;
  isLoading: boolean;
  login: () => void;
  logout: () => void;
}

/**
 * Exchange an authorization code for tokens using the Cognito token endpoint.
 */
async function exchangeCodeForTokens(code: string): Promise<void> {
  const tokenEndpoint = `https://${cognitoConfig.domain}/oauth2/token`;

  const body = new URLSearchParams({
    grant_type: 'authorization_code',
    client_id: cognitoConfig.clientId,
    code,
    redirect_uri: cognitoConfig.redirectUri,
  });

  const response = await fetch(tokenEndpoint, {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: body.toString(),
  });

  if (!response.ok) {
    throw new Error(`Token exchange failed: ${response.status}`);
  }

  const data = await response.json();

  storeTokens({
    idToken: data.id_token,
    accessToken: data.access_token,
    refreshToken: data.refresh_token,
  });
}

/**
 * React hook for Cognito authentication using the Hosted UI flow.
 *
 * Flow:
 * 1. User clicks login → redirected to Cognito Hosted UI
 * 2. After login, Cognito redirects back with ?code=...
 * 3. This hook detects the code, exchanges it for tokens
 * 4. Tokens stored in localStorage, used for API calls
 */
export function useAuth(): AuthState {
  const [isAuthenticated, setIsAuthenticated] = useState(false);
  const [isLoading, setIsLoading] = useState(true);

  useEffect(() => {
    async function handleAuth() {
      // Check for authorization code in URL (callback from Cognito)
      const urlParams = new URLSearchParams(window.location.search);
      const code = urlParams.get('code');

      if (code) {
        try {
          await exchangeCodeForTokens(code);
          // Clean up the URL
          window.history.replaceState({}, document.title, window.location.pathname);
          setIsAuthenticated(true);
        } catch (error) {
          console.error('Authentication failed:', error);
          clearTokens();
          setIsAuthenticated(false);
        }
      } else {
        // Check if we already have a valid token
        const hasValidToken = getIdToken() !== null && !isTokenExpired();
        setIsAuthenticated(hasValidToken);
      }

      setIsLoading(false);
    }

    handleAuth();
  }, []);

  const login = useCallback(() => {
    window.location.href = getLoginUrl();
  }, []);

  const logout = useCallback(() => {
    clearTokens();
    setIsAuthenticated(false);
    window.location.href = getLogoutUrl();
  }, []);

  return { isAuthenticated, isLoading, login, logout };
}
