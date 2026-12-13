<?php

namespace App\Jobs\Middleware;

use App\Telegram\Exceptions\TelegramRateLimitedException;
use Closure;

/**
 * On 429 the job goes back to the queue for exactly retry_after seconds.
 */
final class RespectTelegramRateLimit
{
    /**
     * @param  Closure(object): void  $next
     */
    public function handle(object $job, Closure $next): void
    {
        try {
            $next($job);
        } catch (TelegramRateLimitedException $e) {
            if (! method_exists($job, 'release')) {
                throw $e;
            }

            $job->release($e->retryAfter());
        }
    }
}
