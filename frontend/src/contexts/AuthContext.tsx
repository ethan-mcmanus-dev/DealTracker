/**
 * Authentication context for managing user state.
 *
 * With httpOnly cookies, the frontend never touches tokens directly.
 * We just call /auth/me on mount — if the cookie is valid, we get
 * the user back. If not, the user isn't logged in.
 */

import React, { createContext, useContext, useState, useEffect, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { authApi, API_BASE_URL } from '../api/client';
import type { User, LoginRequest, RegisterRequest } from '../types';

interface AuthContextType {
  user: User | null;
  loading: boolean;
  login: (credentials: LoginRequest) => Promise<void>;
  register: (data: RegisterRequest) => Promise<void>;
  logout: () => Promise<void>;
  loginWithGoogle: () => void;
  isAuthenticated: boolean;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

interface AuthProviderProps {
  children: ReactNode;
}

export const AuthProvider: React.FC<AuthProviderProps> = ({ children }) => {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const navigate = useNavigate();

  /**
   * Check authentication status on mount.
   *
   * No localStorage check needed — we just call /auth/me.
   * If the httpOnly cookie is present and valid, we get the user.
   * If not (expired, missing, etc.), we silently treat them as logged out.
   */
  useEffect(() => {
    const checkAuth = async () => {
      try {
        const currentUser = await authApi.getCurrentUser();
        setUser(currentUser);
      } catch {
        // Not authenticated — that's fine, user will see login page
        setUser(null);
      }
      setLoading(false);
    };

    checkAuth();
  }, []);

  const login = async (credentials: LoginRequest): Promise<void> => {
    try {
      await authApi.login(credentials);
      // Cookies are set by the backend — now fetch the user profile
      const currentUser = await authApi.getCurrentUser();
      setUser(currentUser);
      navigate('/dashboard');
    } catch (error) {
      console.error('Login failed:', error);
      throw error;
    }
  };

  const register = async (data: RegisterRequest): Promise<void> => {
    try {
      // Register sets cookies too, so user is immediately authenticated
      await authApi.register(data);
      const currentUser = await authApi.getCurrentUser();
      setUser(currentUser);
      navigate('/dashboard');
    } catch (error) {
      console.error('Registration failed:', error);
      throw error;
    }
  };

  const logout = async (): Promise<void> => {
    await authApi.logout();
    setUser(null);
    navigate('/login');
  };

  const loginWithGoogle = (): void => {
    // Redirect the browser to the backend's Google OAuth endpoint.
    // The backend builds the Google login URL and handles the entire flow —
    // the frontend just needs to send the user there.
    window.location.href = `${API_BASE_URL}/api/v1/auth/google`;
  };

  const value: AuthContextType = {
    user,
    loading,
    login,
    register,
    logout,
    loginWithGoogle,
    isAuthenticated: !!user,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

export const useAuth = (): AuthContextType => {
  const context = useContext(AuthContext);

  if (context === undefined) {
    throw new Error('useAuth must be used within an AuthProvider');
  }

  return context;
};