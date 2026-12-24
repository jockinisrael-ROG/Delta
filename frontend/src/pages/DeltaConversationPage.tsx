import { DeltaCommandBar } from '../components/delta/DeltaCommandBar';
import { DeltaConversationStream } from '../components/delta/DeltaConversationStream';

export function DeltaConversationPage() {
  return (
    <div className="flex-1 flex flex-col min-h-0 overflow-hidden">
      <DeltaConversationStream />
      <DeltaCommandBar autoFocus />
    </div>
  );
}
