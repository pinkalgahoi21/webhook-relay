import React, { createContext, useContext, useEffect, useState, useCallback } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { api, getAuthToken, setAuthToken, UNAUTHORIZED_EVENT } from '../api/client';
import { LoginRequest, SignupRequest, RequestOtpRequest, VerifyOtpSignupRequest, RequestOtpResponse } from '../api/types';

interface AuthContextType {
  token: string | null;
  email: string | null;
  isAuthenticated: boolean;
  login: (data: LoginRequest) => Promise<void>;
  signup: (data: SignupRequest) => Promise<void>;
  requestSignupOtp: (data: RequestOtpRequest) => Promise<RequestOtpResponse>;
  verifySignupOtp: (data: VerifyOtpSignupRequest) => Promise<void>;
  logout: () => void;
  sessionExpiredMsg: string | null;
  clearSessionExpiredMsg: () => void;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

const USER_EMAIL_KEY = 'relay_user_email';

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const queryClient = useQueryClient();
  const [token, setToken] = useState<string | null>(() => getAuthToken());
  const [email, setEmail] = useState<string | null>(() => {
    try {
      return sessionStorage.getItem(USER_EMAIL_KEY);
    } catch {
      return null;
    }
  });
  const [sessionExpiredMsg, setSessionExpiredMsg] = useState<string | null>(null);

  // Sync token changes to client store
  const updateAuth = useCallback((newToken: string | null, newEmail: string | null) => {
    // Cached tenant data must never survive a login or logout.
    queryClient.clear();
    setToken(newToken);
    setEmail(newEmail);
    setAuthToken(newToken);
    try {
      if (newEmail) {
        sessionStorage.setItem(USER_EMAIL_KEY, newEmail);
      } else {
        sessionStorage.removeItem(USER_EMAIL_KEY);
      }
    } catch {
      // Ignore
    }
  }, [queryClient]);

  const login = async (data: LoginRequest) => {
    const res = await api.auth.login(data);
    updateAuth(res.access_token, data.email.toLowerCase().trim());
    setSessionExpiredMsg(null);
  };

  const signup = async (data: SignupRequest) => {
    await api.auth.signup(data);
    // Auto login after signup
    await login({ email: data.email, password: data.password });
  };

  const requestSignupOtp = async (data: RequestOtpRequest): Promise<RequestOtpResponse> => {
    return await api.auth.requestOtp(data);
  };

  const verifySignupOtp = async (data: VerifyOtpSignupRequest): Promise<void> => {
    await api.auth.verifyOtp(data);
    await login({ email: data.email, password: data.password });
  };

  const logout = useCallback(() => {
    updateAuth(null, null);
  }, [updateAuth]);

  // Listen for 401 session expiration
  useEffect(() => {
    const handleUnauthorized = (e: Event) => {
      const customEvent = e as CustomEvent<{ message?: string }>;
      logout();
      setSessionExpiredMsg(customEvent.detail?.message || 'Your session has expired. Please log in again.');
    };

    window.addEventListener(UNAUTHORIZED_EVENT, handleUnauthorized);
    return () => {
      window.removeEventListener(UNAUTHORIZED_EVENT, handleUnauthorized);
    };
  }, [logout]);

  const clearSessionExpiredMsg = () => setSessionExpiredMsg(null);

  return (
    <AuthContext.Provider
      value={{
        token,
        email,
        isAuthenticated: !!token,
        login,
        signup,
        requestSignupOtp,
        verifySignupOtp,
        logout,
        sessionExpiredMsg,
        clearSessionExpiredMsg,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = (): AuthContextType => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};

