/**
 * Cognito configuration loaded from environment variables.
 * Set these in a .env file or your deployment environment.
 */
export const cognitoConfig = {
  userPoolId: import.meta.env.VITE_COGNITO_USER_POOL_ID || '',
  clientId: import.meta.env.VITE_COGNITO_CLIENT_ID || '',
  domain: import.meta.env.VITE_COGNITO_DOMAIN || '',
  redirectUri: import.meta.env.VITE_COGNITO_REDIRECT_URI || window.location.origin,
};

/**
 * Construct the Cognito Hosted UI login URL.
 */
export function getLoginUrl(): string {
  const params = new URLSearchParams({
    client_id: cognitoConfig.clientId,
    response_type: 'code',
    scope: 'openid profile email',
    redirect_uri: cognitoConfig.redirectUri,
  });
  return `https://${cognitoConfig.domain}/login?${params.toString()}`;
}

/**
 * Construct the Cognito Hosted UI logout URL.
 */
export function getLogoutUrl(): string {
  const params = new URLSearchParams({
    client_id: cognitoConfig.clientId,
    logout_uri: cognitoConfig.redirectUri,
  });
  return `https://${cognitoConfig.domain}/logout?${params.toString()}`;
}
