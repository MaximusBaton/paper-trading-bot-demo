<?php

namespace Tests\Feature;

use App\Console\Commands\DailyReport;
use App\Filament\Resources\TelegramMessages\Pages\ListTelegramMessages;
use App\Jobs\Middleware\RespectTelegramRateLimit;
use App\Jobs\SendTelegramMessage;
use App\Models\Event;
use App\Models\TelegramMessage;
use App\Models\User;
use App\Telegram\BotApi;
use App\Telegram\Exceptions\TelegramRateLimitedException;
use App\Telegram\Exceptions\TelegramUnavailableException;
use App\Telegram\Notifier;
use Carbon\CarbonImmutable;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Http\Client\ConnectionException;
use Illuminate\Http\Client\Request;
use Illuminate\Support\Facades\Artisan;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Facades\Queue;
use Livewire\Livewire;
use Tests\Concerns\LoadsEngineRows;
use Tests\TestCase;

/**
 * Telegram notifications: only sent, never read; live events only; they wait while Telegram or the admin panel is down.
 */
class TelegramTest extends TestCase
{
    use LoadsEngineRows;
    use RefreshDatabase;

    private const TOKEN = '123456:test-token-not-real';

    public function test_new_live_events_become_one_message_each_and_replay_events_none(): void
    {
        Queue::fake();
        $live = $this->event('live', 'cycle_started', 'Cycle 3 started: first order 184.09 USDC at 61.6.');
        $replay = $this->event('replay', 'cycle_started', 'Cycle 9 started.');

        $this->runCommand('notifications:send');
        $this->runCommand('notifications:send');

        $message = TelegramMessage::query()->sole();
        $this->assertSame($live, $message->event_id);
        $this->assertSame("<b>Cycle started</b> · paper trading, HYPE\nCycle 3 started: first order 184.09 USDC at 61.6.", $message->text);
        $this->assertSame('queued', $message->status);
        $this->assertNotNull(Event::query()->findOrFail($live)->notified_at);
        $this->assertNull(Event::query()->findOrFail($replay)->notified_at);
        Queue::assertPushed(SendTelegramMessage::class, 1);
    }

    public function test_t16_events_written_while_the_admin_panel_was_down_are_sent_when_it_is_back(): void
    {
        Queue::fake();
        // The engine wrote these while no scheduler ran.
        foreach (['cycle_started', 'grid_order_filled', 'cycle_closed'] as $type) {
            $this->event('live', $type, "{$type} <b>with</b> & signs");
        }

        $this->runCommand('notifications:send');

        $this->assertSame(['cycle_started', 'grid_order_filled', 'cycle_closed'], TelegramMessage::query()->orderBy('id')->pluck('kind')->all());
        $this->assertStringContainsString('cycle_closed &lt;b&gt;with&lt;/b&gt; &amp; signs', TelegramMessage::query()->orderByDesc('id')->firstOrFail()->text);
        $this->assertSame(0, Event::query()->whereNull('notified_at')->count());
    }

    public function test_the_log_driver_sends_nothing_out(): void
    {
        Http::preventStrayRequests();
        $message = Notifier::queue('cycle_closed', 'Cycle 3 closed by take-profit.');

        $message->refresh();
        $this->assertSame('log', $message->driver);
        $this->assertSame('sent', $message->status);
        $this->assertNotNull($message->sent_at);
    }

    public function test_the_bot_driver_sends_html_to_the_one_chat(): void
    {
        $this->useBot();
        Http::fake(['api.telegram.org/*' => Http::response(['ok' => true, 'result' => ['message_id' => 1]])]);

        $message = Notifier::queue('drawdown', 'Drawdown reached 10.2%.');

        Http::assertSent(fn (Request $request): bool => $request->url() === 'https://api.telegram.org/bot'.self::TOKEN.'/sendMessage'
            && $request['chat_id'] === '-100500'
            && $request['parse_mode'] === 'HTML'
            && $request['text'] === "<b>Drawdown alert</b> · paper trading, HYPE\nDrawdown reached 10.2%.");
        $this->assertSame('sent', $message->refresh()->status);
    }

    public function test_t16_while_telegram_is_down_the_message_waits_and_goes_out_later(): void
    {
        Queue::fake();
        $this->useBot();
        $message = Notifier::queue('cycle_closed', 'Cycle 3 closed.');
        $job = new SendTelegramMessage($message->id);

        Http::fake(['api.telegram.org/*' => Http::sequence()
            ->push(['ok' => false, 'error_code' => 502, 'description' => 'Bad Gateway'], 502)
            ->push(['ok' => true, 'result' => []])]);
        try {
            $job->handle(app(BotApi::class));
            $this->fail('A failing Telegram must put the job back in the queue');
        } catch (TelegramUnavailableException) {
        }
        $message->refresh();
        $this->assertSame('retrying', $message->status);
        $this->assertStringContainsString('Bad Gateway', (string) $message->error);
        $this->assertEquals($message->created_at->addHours(24), $job->retryUntil());

        $job->handle(app(BotApi::class));
        $this->assertSame('sent', $message->refresh()->status);
        $this->assertNull($message->error);
    }

    public function test_an_unreachable_telegram_never_shows_the_token(): void
    {
        Queue::fake();
        $this->useBot();
        $message = Notifier::queue('cycle_closed', 'Cycle 3 closed.');
        Http::fake(fn () => throw new ConnectionException('cURL error 6: could not resolve https://api.telegram.org/bot'.self::TOKEN.'/sendMessage'));

        try {
            (new SendTelegramMessage($message->id))->handle(app(BotApi::class));
        } catch (TelegramUnavailableException $e) {
            $this->assertStringNotContainsString(self::TOKEN, $e->getMessage());
        }
        $this->assertStringNotContainsString(self::TOKEN, (string) $message->refresh()->error);
        $this->assertStringContainsString('[bot-token]', (string) $message->error);
    }

    public function test_a_message_telegram_refuses_is_not_tried_again(): void
    {
        $this->useBot();
        Http::fake(['api.telegram.org/*' => Http::response(['ok' => false, 'error_code' => 400, 'description' => 'Bad Request: chat not found'], 400)]);

        $message = Notifier::queue('cycle_closed', 'Cycle 3 closed.');

        $message->refresh();
        $this->assertSame('failed', $message->status);
        $this->assertStringContainsString('chat not found', (string) $message->error);
    }

    public function test_the_bot_driver_without_a_token_fails_with_the_reason(): void
    {
        config(['telegram.driver' => 'bot', 'telegram.bot_token' => '', 'telegram.chat_id' => '']);
        Http::preventStrayRequests();

        $message = Notifier::queue('cycle_closed', 'Cycle 3 closed.');

        $this->assertSame('failed', $message->refresh()->status);
        $this->assertStringContainsString('TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is not set', (string) $message->error);
    }

    public function test_on_429_the_job_waits_exactly_as_long_as_telegram_asks(): void
    {
        $job = (new SendTelegramMessage(1))->withFakeQueueInteractions();

        (new RespectTelegramRateLimit)->handle($job, function (): void {
            throw new TelegramRateLimitedException('sendMessage', 429, 'Too Many Requests', ['retry_after' => 7]);
        });

        $job->assertReleased(7);
    }

    public function test_t17_an_engine_without_a_heartbeat_is_announced_once_and_its_return_too(): void
    {
        Queue::fake();
        $this->liveState(heartbeatSecondsAgo: 45);

        $this->runCommand('engine:watch');
        $this->runCommand('engine:watch');
        $this->assertSame(['engine_offline'], TelegramMessage::query()->pluck('kind')->all());
        $this->assertStringContainsString('It is not trading', TelegramMessage::query()->sole()->text);

        $this->liveState(heartbeatSecondsAgo: 1);
        $this->runCommand('engine:watch');
        $this->runCommand('engine:watch');
        $this->assertSame(['engine_offline', 'engine_back'], TelegramMessage::query()->orderBy('id')->pluck('kind')->all());
    }

    public function test_t08_market_data_older_than_a_minute_is_announced_once(): void
    {
        Queue::fake();
        $this->liveState(heartbeatSecondsAgo: 1, bookSecondsAgo: 20);
        $this->runCommand('engine:watch');
        $this->assertSame(0, TelegramMessage::query()->count());

        $this->liveState(heartbeatSecondsAgo: 1, bookSecondsAgo: 75);
        $this->runCommand('engine:watch');
        $this->runCommand('engine:watch');
        $this->liveState(heartbeatSecondsAgo: 1, bookSecondsAgo: 1);
        $this->runCommand('engine:watch');

        $this->assertSame(['data_stale', 'data_fresh'], TelegramMessage::query()->orderBy('id')->pluck('kind')->all());
    }

    public function test_the_daily_report_names_the_drawdown_and_the_longest_cycle_next_to_the_result(): void
    {
        $this->loadEngineRows();

        $text = DailyReport::text(CarbonImmutable::parse('2026-12-14 00:05:00', 'UTC'));

        $this->assertStringStartsWith('Dec 13, 2026 (UTC). Paper trades, not real money.', $text);
        $this->assertStringContainsString('All closed cycles: ', $text);
        $this->assertStringContainsString('Largest drawdown so far: ', $text);
        $this->assertStringContainsString('Longest cycle: ', $text);
        $this->assertStringNotContainsStringIgnoringCase('win', $text);
    }

    public function test_the_notifications_page_shows_each_message_and_its_delivery(): void
    {
        $this->actingAs(User::factory()->admin()->create());
        Notifier::queue('cycle_closed', 'Cycle 3 closed by take-profit.');

        Livewire::test(ListTelegramMessages::class)
            ->assertSee('Cycle 3 closed by take-profit.')
            ->assertSee('written to the log')
            ->assertSee('TELEGRAM_DRIVER=log');
    }

    private function runCommand(string $command): void
    {
        $this->assertSame(0, Artisan::call($command));
    }

    private function useBot(): void
    {
        config(['telegram.driver' => 'bot', 'telegram.bot_token' => self::TOKEN, 'telegram.chat_id' => '-100500']);
    }

    private function event(string $account, string $type, string $message): int
    {
        return DB::table('events')->insertGetId([
            'account' => $account,
            'type' => $type,
            'message' => $message,
            'occurred_at' => now('UTC'),
        ]);
    }

    private function liveState(int $heartbeatSecondsAgo, int $bookSecondsAgo = 1): void
    {
        $now = CarbonImmutable::now('UTC');
        DB::table('engine_state')->updateOrInsert(['account' => 'live'], [
            'status' => 'running',
            'heartbeat_at' => $now->subSeconds($heartbeatSecondsAgo),
            'book_at' => $now->subSeconds($bookSecondsAgo),
            'candles_at' => $now->subSeconds(1),
            'exchange_ok' => true,
            'updated_at' => $now,
        ]);
    }
}
