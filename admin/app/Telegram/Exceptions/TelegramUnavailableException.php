<?php

namespace App\Telegram\Exceptions;

/**
 * Telegram could not be reached or returned 5xx: worth retrying later.
 */
class TelegramUnavailableException extends TelegramException {}
