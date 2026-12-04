import { normalizeAgentConfigs } from '@/types/interface';
import { loggers } from '@/utils/logger';
import { isTauri } from '@/utils/paths';
import { useAppStore } from '@/stores/appStore';
import { getCurrentControllerAndResource } from '@/stores/helpers';

import { maaService } from './maaService';

const log = loggers.task;

const STOP_TIMEOUT_MS = 8000;
const STOP_REPOST_INTERVAL_MS = 800;
const STOP_POLL_INTERVAL_MS = 100;

const stopPromises = new Map<string, Promise<boolean>>();

/**
 * Android emulator (Adb) only: the stop requests of an instance, counted while an Android start of that instance is
 * being prepared or submitted (watchAndroidStart). The backend's Android run slot only exists once the start request
 * has arrived, so the toolbar checks for a stop right before it sends the request and again after the backend answered.
 * Win32 and native Mac starts never create an entry; their stops only look up a missing one.
 */
const androidStartStops = new Map<string, { stops: number }>();

export interface AndroidStartWatch {
  /** A stop of this instance was requested since the watch began. */
  stopped(): boolean;
  end(): void;
}

export function watchAndroidStart(instanceId: string): AndroidStartWatch {
  const entry = { stops: 0 };
  androidStartStops.set(instanceId, entry);
  return {
    stopped: () => entry.stops > 0,
    end: () => {
      if (androidStartStops.get(instanceId) === entry) androidStartStops.delete(instanceId);
    },
  };
}

/** The instance whose Android start is being watched, if any (only one start runs at a time). */
export function watchedAndroidStart(): string | undefined {
  return androidStartStops.keys().next().value;
}

/**
 * Android compensations (the fresh stop after a start reply, with its cleanup) still pending, by instance, whatever
 * controller the instance has selected since: every start of that instance waits until it settles.
 */
const androidCompensations = new Map<string, Promise<boolean>>();

export function androidCompensationPending(instanceId: string): boolean {
  return androidCompensations.has(instanceId);
}

/** A stop of this instance (including an Android compensating stop and its cleanup) has not settled yet. */
export function androidStopPending(instanceId: string): boolean {
  return stopPromises.has(instanceId);
}

/** The instance's selected controller is Adb (the Android emulator). */
export function instanceSelectsAdb(instanceId: string): boolean {
  const state = useAppStore.getState();
  const { controllerName } = getCurrentControllerAndResource(state, instanceId);
  return state.projectInterface?.controller.find((c) => c.name === controllerName)?.type === 'Adb';
}

/**
 * Why an Android (Adb) start is refused before anything runs, or null. Pre-actions and pretasks start programs on this
 * computer, which an emulator run never needs; the whole batch is refused rather than run without them.
 */
export function androidStartRefusal(
  preActions: ReadonlyArray<{ enabled: boolean; program: string }> | undefined,
  hasPretask: boolean,
  explorationBusy = false,
): string | null {
  if ((preActions ?? []).some((action) => action.enabled && action.program.trim())) {
    return '安卓模拟器不运行前置程序（它们会在这台电脑上启动程序）：请先停用或删除这个配置的前置程序，再开始。';
  }
  if (hasPretask) {
    return '安卓模拟器不运行前置任务（它们会在这台电脑上启动程序）：请先取消勾选前置任务，再开始。';
  }
  if (explorationBusy) return EXPLORATION_BUSY;
  return null;
}

/** An Android start never stops or pauses the exploration assist (design 2.1); it waits for the user to turn it off. */
export const EXPLORATION_BUSY = '辅助功能正在运行：安卓任务不会停掉它，请先关闭辅助功能，再开始。';

/**
 * Android emulator: the controller of each run, captured when the run starts (isRunning turns true), so a later change
 * of the instance's selection (a tab-config import) does not change how its end is reported.
 */
const androidRunStarts = new Map<string, boolean>();
/** Android runs: the display name of each selected task, by selected_task_id (task IDs exist only for posted tasks). */
const androidRunNames = new Map<string, Record<string, string>>();

export function noteAndroidRunNames(instanceId: string, names: Record<string, string>): void {
  androidRunNames.set(instanceId, names);
}

export function noteRunStarts(
  instances: ReadonlyArray<{ id: string; isRunning: boolean }>,
  previous: ReadonlyArray<{ id: string; isRunning: boolean }>,
): void {
  for (const instance of instances) {
    if (instance.isRunning && !previous.find((item) => item.id === instance.id)?.isRunning) {
      androidRunStarts.set(instance.id, instanceSelectsAdb(instance.id));
    }
  }
}

/**
 * The run-result push for an Android run that just ended, from its terminal snapshot: undefined when the run was not
 * an Android run (the caller keeps upstream's handling), null when nothing is pushed (stopped: no Succeeded/Failed).
 */
export function androidRunEnd(instanceId: string, name: string): { title: string; content: string } | null | undefined {
  const adb = androidRunStarts.get(instanceId) ?? instanceSelectsAdb(instanceId);
  const names = androidRunNames.get(instanceId);
  androidRunStarts.delete(instanceId);
  androidRunNames.delete(instanceId);
  if (!adb) return undefined;
  const state = useAppStore.getState();
  const overall = state.instanceTaskStatus[instanceId];
  if (overall !== 'Succeeded' && overall !== 'Failed') return null;
  const tasks = state.instances.find((item) => item.id === instanceId)?.selectedTasks ?? [];
  const mapping = Object.entries(state.maaTaskIdMapping[instanceId] ?? {});
  const label = (selectedId: string) => {
    if (names?.[selectedId]) return names[selectedId];
    const maaTaskId = mapping.find(([, id]) => id === selectedId)?.[0];
    const task = tasks.find((item) => item.id === selectedId);
    return (maaTaskId !== undefined ? state.taskIdToName[Number(maaTaskId)] : undefined) ??
      task?.customName ?? task?.taskName ?? selectedId;
  };
  const statuses = Object.entries(state.instanceTaskRunStatus[instanceId] ?? {});
  const succeeded = statuses.filter(([, status]) => status === 'succeeded').map(([id]) => label(id));
  const failed = statuses.filter(([, status]) => status === 'failed').map(([id]) => label(id));
  if (succeeded.length === 0 && failed.length === 0) return null;
  const title = failed.length
    ? `MaaNikki：${failed.length} 个任务未完成`
    : overall === 'Failed' ? 'MaaNikki：任务未完成' : 'MaaNikki：任务已完成';
  const content = [`配置：${name}`, `完成 ${succeeded.length} 个`,
    ...(failed.length ? [`未完成：${failed.join('、')}`] : [])].join('\n');
  return { title, content };
}

/**
 * The controller a start's option overrides and telemetry name. A scheduled run may target an instance other than the
 * current tab; when either of them is the Android emulator the run's own (the target's) controller is used, otherwise
 * the current tab's as upstream does.
 */
export function controllerForRun(
  run: { name?: string; type?: string },
  tab: { name?: string; type?: string },
): string | undefined {
  return run.type === 'Adb' || tab.type === 'Adb' ? run.name : tab.name;
}

async function waitForTaskStop(instanceId: string) {
  const start = Date.now();
  let lastPost = start;

  while (Date.now() - start < STOP_TIMEOUT_MS) {
    const running = await maaService.isRunning(instanceId);
    if (!running) {
      return true;
    }

    if (Date.now() - lastPost >= STOP_REPOST_INTERVAL_MS) {
      try {
        await maaService.stopTask(instanceId);
        lastPost = Date.now();
      } catch (error) {
        log.warn(`[task-stop#${instanceId}] 重发停止请求失败:`, error);
      }
    }

    await new Promise((resolve) => setTimeout(resolve, STOP_POLL_INTERVAL_MS));
  }

  return false;
}

function cleanupTaskState(instanceId: string) {
  const state = useAppStore.getState();
  // Android emulator: the explicit "no result" first, so the run-result notifier already sees it when isRunning flips.
  if (instanceSelectsAdb(instanceId)) state.setInstanceTaskStatus(instanceId, null);
  state.updateInstance(instanceId, { isRunning: false });
  state.setInstanceTaskStatus(instanceId, null);
  state.setInstanceCurrentTaskId(instanceId, null);
  state.clearScheduleExecution(instanceId);
}

export interface StopOptions {
  /**
   * Android emulator only (ignored unless an Android start of the instance is being watched): send a new backend stop
   * even while an earlier stop of this instance is still pending. The toolbar's compensating stop after a start
   * response uses it: the earlier stop may have reached the backend before the run slot existed (so it stopped
   * nothing) and its reply may still be on the way; joining it would never reach the run the start has just admitted.
   */
  fresh?: boolean;
}

export async function stopInstanceTasks(instanceId: string, options: StopOptions = {}): Promise<boolean> {
  const androidStart = androidStartStops.get(instanceId);
  if (androidStart) androidStart.stops += 1;
  const existing = stopPromises.get(instanceId);
  if (existing && androidStart && options.fresh) {
    // One pending operation with the earlier stop and the cleanup: a new start of this instance waits for it.
    const combined: Promise<boolean> = stopAgainWhilePending(instanceId, existing).finally(() => {
      if (stopPromises.get(instanceId) === combined) stopPromises.delete(instanceId);
      if (androidCompensations.get(instanceId) === combined) androidCompensations.delete(instanceId);
    });
    stopPromises.set(instanceId, combined);
    androidCompensations.set(instanceId, combined);
    return combined;
  }
  if (existing) {
    return existing;
  }
  return startStop(instanceId);
}

/**
 * The fresh stop of an Android start while an earlier stop is pending: the backend stop is sent now; once the earlier
 * stop has settled, the run is waited for and cleaned up unless the earlier stop already did. Any new start of the
 * instance is refused until this settles (androidCompensationPending), so nothing here can reach a later run.
 */
async function stopAgainWhilePending(instanceId: string, earlier: Promise<boolean>): Promise<boolean> {
  log.info(`[task-stop#${instanceId}] 再次发送停止（之前的停止还没返回）`);
  try {
    await maaService.stopTask(instanceId);
  } catch (error) {
    log.warn(`[task-stop#${instanceId}] 再次发送停止失败:`, error);
  }
  const earlierStopped = await earlier.catch(() => false);
  if (earlierStopped && !(await maaService.isRunning(instanceId).catch(() => true))) return true;
  if (!(await waitForTaskStop(instanceId))) return false;
  const agentConfigs = normalizeAgentConfigs(useAppStore.getState().projectInterface?.agent);
  if (agentConfigs && agentConfigs.length > 0) await maaService.stopAgent(instanceId);
  cleanupTaskState(instanceId);
  return true;
}

function startStop(instanceId: string): Promise<boolean> {
  const stopPromise = (async () => {
    log.info(`[task-stop#${instanceId}] 停止任务`);

    try {
      await maaService.stopTask(instanceId);
    } catch (error) {
      const stillRunning = await maaService.isRunning(instanceId).catch(() => false);
      if (stillRunning) {
        throw error;
      }
      log.info(`[task-stop#${instanceId}] Tasker 已停止，跳过首次 stop 错误`);
    }

    const stopped = await waitForTaskStop(instanceId);
    if (!stopped) {
      log.warn(`[task-stop#${instanceId}] 等待任务停止超时，保留运行状态`);
      return false;
    }

    const agentConfigs = normalizeAgentConfigs(useAppStore.getState().projectInterface?.agent);
    if (agentConfigs && agentConfigs.length > 0) {
      await maaService.stopAgent(instanceId);
    }

    cleanupTaskState(instanceId);
    return true;
  })().finally(() => {
    if (stopPromises.get(instanceId) === stopPromise) stopPromises.delete(instanceId);
  });

  stopPromises.set(instanceId, stopPromise);
  return stopPromise;
}

export async function stopInstanceTasksAndExitApp(instanceId: string): Promise<boolean> {
  const stopped = await stopInstanceTasks(instanceId);
  if (!stopped) {
    return false;
  }

  if (!isTauri()) {
    return true;
  }

  const { exit } = await import('@tauri-apps/plugin-process');
  await exit(0);
  return true;
}
