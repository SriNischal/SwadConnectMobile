import { runtimeConfig } from '@swad/shared';
import { ConnectedClient } from '@swad/shared';
export const connected = new ConnectedClient('customer',import.meta.env.VITE_USE_MOCKS !== 'true',import.meta.env.VITE_API_URL ?? '/api/v1',(runtimeConfig().publicMediaBase || import.meta.env.VITE_PUBLIC_MEDIA_BASE));
export const CONNECTED = connected.enabled;
