/**
 * API client for communicating with the FastAPI backend.
 *
 * Uses httpOnly cookies for authentication (set by the backend).
 * The browser handles cookie storage and sending automatically —
 * we just need withCredentials: true so cookies are included
 * on cross-origin requests (frontend :5173 → backend :8000).
 */

import axios from 'axios';
import type { AxiosInstance, AxiosError } from 'axios';
import type {
  User,
  Store,
  Product,
  ProductWithHistory,
  UserPreference,
  LoginRequest,
  RegisterRequest,
  AuthResponse,
} from '../types';

export const API_BASE_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000';
const API_V1_PREFIX = '/api/v1';

/**
 * Axios instance configured for API requests.
 *
 * withCredentials: true is critical — it tells the browser to include
 * cookies when making requests to a different origin. Without it,
 * the httpOnly auth cookies set by the backend would be ignored.
 */
const apiClient: AxiosInstance = axios.create({
  baseURL: `${API_BASE_URL}${API_V1_PREFIX}`,
  headers: {
    'Content-Type': 'application/json',
  },
  withCredentials: true,
});

// Track whether we're currently refreshing to avoid infinite loops
let isRefreshing = false;
let failedQueue: Array<{
  resolve: (value?: unknown) => void;
  reject: (reason?: unknown) => void;
}> = [];

const processQueue = (error: unknown | null) => {
  failedQueue.forEach((prom) => {
    if (error) {
      prom.reject(error);
    } else {
      prom.resolve();
    }
  });
  failedQueue = [];
};

/**
 * Response interceptor: handles token expiry gracefully.
 *
 * When a request gets a 401, instead of immediately logging the user out,
 * we try to refresh the access token first. If refresh succeeds, we retry
 * the original request. Only if refresh also fails do we redirect to login.
 *
 * The queue mechanism ensures that if multiple requests fail simultaneously
 * (e.g. the dashboard loads 3 APIs at once), we only refresh once and
 * retry all of them after.
 */
apiClient.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    const originalRequest = error.config as typeof error.config & { _retry?: boolean };

    if (error.response?.status === 401 && originalRequest && !originalRequest._retry) {
      // Don't try to refresh if the failing request IS the refresh endpoint
      // or /auth/me (which is called on mount to check if we're logged in)
      if (
        originalRequest.url?.includes('/auth/refresh') ||
        originalRequest.url?.includes('/auth/me')
      ) {
        return Promise.reject(error);
      }

      if (isRefreshing) {
        // Another refresh is already in progress — queue this request
        return new Promise((resolve, reject) => {
          failedQueue.push({ resolve, reject });
        }).then(() => apiClient(originalRequest));
      }

      originalRequest._retry = true;
      isRefreshing = true;

      try {
        await apiClient.post('/auth/refresh');
        processQueue(null);
        // Retry the original request with the new cookie
        return apiClient(originalRequest);
      } catch (refreshError) {
        processQueue(refreshError);
        // Don't redirect here — let the AuthContext handle navigation.
        // A hard redirect causes infinite loops when the user isn't logged in.
        return Promise.reject(refreshError);
      } finally {
        isRefreshing = false;
      }
    }

    return Promise.reject(error);
  }
);

/**
 * Authentication API endpoints.
 */
export const authApi = {
  /**
   * Register a new user account.
   * The backend sets auth cookies automatically on the response.
   */
  register: async (data: RegisterRequest): Promise<User> => {
    const response = await apiClient.post<User>('/auth/register', data);
    return response.data;
  },

  /**
   * Login with email and password.
   * The backend sets httpOnly cookies — we don't need to store anything.
   */
  login: async (data: LoginRequest): Promise<AuthResponse> => {
    const formData = new FormData();
    formData.append('username', data.username);
    formData.append('password', data.password);

    const response = await apiClient.post<AuthResponse>('/auth/login', formData, {
      headers: {
        'Content-Type': 'application/x-www-form-urlencoded',
      },
    });

    return response.data;
  },

  /**
   * Get current authenticated user profile.
   */
  getCurrentUser: async (): Promise<User> => {
    const response = await apiClient.get<User>('/auth/me');
    return response.data;
  },

  /**
   * Logout — tells the backend to clear cookies and revoke the refresh token.
   */
  logout: async (): Promise<void> => {
    try {
      await apiClient.post('/auth/logout');
    } catch {
      // Even if the request fails, we still want to redirect to login
    }
  },
};

/**
 * Store API endpoints.
 */
export const storeApi = {
  listStores: async (params?: {
    city?: string;
    max_distance_km?: number;
  }): Promise<Store[]> => {
    const response = await apiClient.get<Store[]>('/stores/', { params });
    return response.data;
  },

  getStore: async (storeId: number): Promise<Store> => {
    const response = await apiClient.get<Store>(`/stores/${storeId}`);
    return response.data;
  },
};

/**
 * Product (deals) API endpoints.
 */
export const productApi = {
  listProducts: async (params?: {
    city?: string;
    store_id?: number;
    category?: string;
    min_discount?: number;
    search?: string;
    limit?: number;
    use_preferences?: boolean;
  }): Promise<Product[]> => {
    const response = await apiClient.get<Product[]>('/products/', { params });
    return response.data;
  },

  getProduct: async (productId: number): Promise<ProductWithHistory> => {
    const response = await apiClient.get<ProductWithHistory>(`/products/${productId}`);
    return response.data;
  },

  getCategories: async (): Promise<string[]> => {
    const response = await apiClient.get<string[]>('/products/categories/list');
    return response.data;
  },
};

/**
 * User preference API endpoints.
 */
export const preferenceApi = {
  getPreferences: async (): Promise<UserPreference> => {
    const response = await apiClient.get<UserPreference>('/preferences/');
    return response.data;
  },

  updatePreferences: async (
    data: Partial<Omit<UserPreference, 'id' | 'user_id' | 'created_at' | 'updated_at'>>
  ): Promise<UserPreference> => {
    const response = await apiClient.patch<UserPreference>('/preferences/', data);
    return response.data;
  },
};

export default apiClient;