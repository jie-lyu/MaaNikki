import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { SwitchTrack } from '@/components/ui/SwitchTrack';
import { maaService } from '@/services/maaService';

interface Props {
  connectedInstance?: string;
  busy: boolean;
}

export function MacSessionInput({ connectedInstance, busy }: Props) {
  const { t } = useTranslation();
  const [enabled, setEnabled] = useState<boolean>();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string>();

  useEffect(() => {
    let cancelled = false;
    maaService.macSessionInput(undefined, connectedInstance).then(
      (value) => {
        if (!cancelled) setEnabled(value);
      },
      () => {
        if (!cancelled) setError('controller.sessionInputUnknown');
      },
    );
    return () => {
      cancelled = true;
    };
  }, [connectedInstance]);

  const change = async (next: boolean) => {
    setSaving(true);
    setError(undefined);
    try {
      setEnabled(await maaService.macSessionInput(next));
    } catch (err) {
      setError(
        String(err).includes('MACOS_SESSION_BUSY')
          ? 'controller.sessionInputBusy'
          : 'controller.sessionInputSaveFailed',
      );
    } finally {
      setSaving(false);
    }
  };

  const disabled = !!connectedInstance || busy || saving || enabled === undefined;
  const active = !!connectedInstance && enabled;
  const status = () => {
    if (error) return t(error);
    if (saving || enabled === undefined) return t('common.loading');
    if (active) return t('controller.sessionInputActive');
    if (connectedInstance) return t('controller.sessionInputDefault');
    return t('controller.sessionInputHint');
  };

  return (
    <div className="space-y-1 text-xs">
      <label className={`flex items-center gap-2 ${disabled ? '' : 'cursor-pointer'}`}>
        <span className="flex-1 text-text-secondary">{t('controller.sessionInput')}</span>
        <input
          type="checkbox"
          role="switch"
          className="peer sr-only"
          checked={enabled ?? false}
          disabled={disabled}
          onChange={(event) => void change(event.target.checked)}
        />
        <SwitchTrack checked={enabled ?? false} compact />
      </label>
      <p className={error ? 'text-error' : active ? 'text-success' : 'text-text-muted'} role="status">
        {status()}
      </p>
    </div>
  );
}
