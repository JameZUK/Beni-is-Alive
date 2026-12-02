import { useEffect } from 'react';
import { gateway } from '../api';
import { loadRecentMessages } from '.';

/** Subscribe to the high-volume `messages` channel only while a debug view is open. */
export function useMessagesChannel(enabled = true): void {
  useEffect(() => {
    if (!enabled) return;
    void loadRecentMessages(300);
    return gateway.retain('messages');
  }, [enabled]);
}
