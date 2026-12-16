// RefreshWorker.kt — fetches every placed widget's resort: hourly in the
// background, and once on demand (a widget placed, a resort picked, a tap).
// Every fetch runs here: Android 15+ denies the network to a fetch made from a
// widget tap's broadcast.
package info.snowdesk.widget

import android.content.Context
import android.os.Build
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.OutOfQuotaPolicy
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.util.concurrent.TimeUnit

class RefreshWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {

    // A failed fetch (a DNS blip, a tunnel) retries with backoff rather than
    // waiting an hour, up to MAX_ATTEMPTS; the hourly schedule is the backstop.
    override suspend fun doWork(): Result = when {
        WidgetState.refreshAll(applicationContext) -> Result.success()
        runAttemptCount < MAX_ATTEMPTS -> Result.retry()
        else -> Result.success()
    }

    companion object {
        private const val PERIODIC = "snowdesk-refresh"
        private const val ONCE = "snowdesk-refresh-now"
        private const val MAX_ATTEMPTS = 4

        private val online = Constraints.Builder()
            .setRequiredNetworkType(NetworkType.CONNECTED)
            .build()

        /** Every hour while a widget is placed. KEEP leaves a running schedule alone. */
        fun schedule(context: Context) {
            val request = PeriodicWorkRequestBuilder<RefreshWorker>(1, TimeUnit.HOURS)
                .setConstraints(online)
                .build()
            WorkManager.getInstance(context)
                .enqueueUniquePeriodicWork(PERIODIC, ExistingPeriodicWorkPolicy.KEEP, request)
        }

        /**
         * Once, as soon as the phone is online. Expedited where the platform
         * runs expedited work as a job (API 31+), so a tap answers in seconds;
         * below that it would need a foreground notification, so it waits.
         */
        fun runNow(context: Context) {
            val builder = OneTimeWorkRequestBuilder<RefreshWorker>()
                .setConstraints(online)
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                builder.setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)
            }
            val request = builder.build()
            WorkManager.getInstance(context).enqueueUniqueWork(ONCE, ExistingWorkPolicy.REPLACE, request)
        }

        fun cancel(context: Context) {
            WorkManager.getInstance(context).cancelUniqueWork(PERIODIC)
        }
    }
}
