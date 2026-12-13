<?php

namespace App\Telegram;

use App\Telegram\Exceptions\TelegramException;
use App\Telegram\Exceptions\TelegramUnavailableException;
use GuzzleHttp\Exception\TransferException;
use Illuminate\Http\Client\ConnectionException;
use Illuminate\Support\Facades\Http;

/**
 * TELEGRAM_DRIVER=bot: sendMessage of the Telegram Bot API, to one chat.
 */
final class HttpBotApi implements BotApi
{
    private const TIMEOUT = 10;

    public function __construct(
        #[\SensitiveParameter] private readonly string $token,
        private readonly string $chatId,
        private readonly string $apiUrl = 'https://api.telegram.org',
    ) {}

    public function send(string $html): void
    {
        if ($this->token === '' || $this->chatId === '') {
            // Retrying will not help: the settings are missing.
            throw new TelegramException('sendMessage', 0, 'TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is not set');
        }

        try {
            $response = Http::acceptJson()
                ->timeout(self::TIMEOUT)
                ->connectTimeout(5)
                ->post("{$this->apiUrl}/bot{$this->token}/sendMessage", [
                    'chat_id' => $this->chatId,
                    'text' => $html,
                    'parse_mode' => 'HTML',
                    'link_preview_options' => ['is_disabled' => true],
                ]);
        } catch (ConnectionException|TransferException $e) {
            // The original exception is not chained: its message and request contain the token in the URL.
            throw new TelegramUnavailableException('sendMessage', 0, $this->redact($e->getMessage()));
        }

        $body = $response->json();
        if (is_array($body) && ($body['ok'] ?? null) === true) {
            return;
        }

        $errorCode = is_array($body) && is_int($body['error_code'] ?? null) ? $body['error_code'] : $response->status();
        $description = is_array($body) && is_string($body['description'] ?? null) ? $body['description'] : 'HTTP '.$response->status();
        /** @var array<string, mixed> $parameters */
        $parameters = is_array($body) && is_array($body['parameters'] ?? null) ? $body['parameters'] : [];

        throw TelegramException::fromError('sendMessage', $errorCode, $this->redact($description), $parameters);
    }

    private function redact(string $text): string
    {
        return $this->token === '' ? $text : str_replace([$this->token, rawurlencode($this->token)], '[bot-token]', $text);
    }
}
