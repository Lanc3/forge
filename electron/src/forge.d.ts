import type { RightPanelTab } from './store/useStore';
import type { Mode } from './types';

export type AppMenuPayload =
  | { action: 'openProject' }
  | { action: 'openSettings' }
  | { action: 'openCommandPalette' }
  | { action: 'setRightTab'; tab: RightPanelTab }
  | { action: 'setMode'; mode: Mode }
  | { action: 'cancel' }
  | { action: 'clearHistory' }
  | { action: 'compact' };

declare global {
  interface Window {
    forge: {
      openDirectory: () => Promise<string | null>;
      onAppMenu: (cb: (payload: AppMenuPayload) => void) => () => void;
    };
  }
}

export {};
