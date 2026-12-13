<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Support\Facades\DB;

/*
 * The engine's MySQL user gets only what docs/contract.md lists:
 * it reads settings and accounts, marks commands handled and writes its own tables.
 * It cannot create, alter or drop tables, change settings or add commands.
 */
return new class extends Migration
{
    /** @var array<string, string> table => privileges */
    private const PRIVILEGES = [
        'accounts' => 'SELECT',
        'settings' => 'SELECT',
        'bot_commands' => 'SELECT, UPDATE (status, result, handled_at)',
        'engine_state' => 'SELECT, INSERT, UPDATE, DELETE',
        'candles' => 'SELECT, INSERT, UPDATE, DELETE',
        'cycles' => 'SELECT, INSERT, UPDATE, DELETE',
        'orders' => 'SELECT, INSERT, UPDATE, DELETE',
        'fills' => 'SELECT, INSERT, DELETE',
        'funding_payments' => 'SELECT, INSERT, DELETE',
        'ledger_entries' => 'SELECT, INSERT, DELETE',
        'decisions' => 'SELECT, INSERT, DELETE',
        'events' => 'SELECT, INSERT, DELETE',
        'equity_points' => 'SELECT, INSERT, DELETE',
    ];

    public function up(): void
    {
        foreach (self::PRIVILEGES as $table => $privileges) {
            DB::statement("GRANT {$privileges} ON {$this->table($table)} TO {$this->engineUser()}");
        }
    }

    public function down(): void
    {
        foreach (array_keys(self::PRIVILEGES) as $table) {
            DB::statement("REVOKE IF EXISTS ALL PRIVILEGES ON {$this->table($table)} FROM {$this->engineUser()}");
        }
    }

    private function table(string $table): string
    {
        return '`'.$this->identifier(DB::getDatabaseName()).'`.`'.$table.'`';
    }

    private function engineUser(): string
    {
        $user = config('database.engine_username');

        return "'".$this->identifier(is_string($user) ? $user : '')."'@'%'";
    }

    // Names come from .env: allow only plain names, so they can be put into SQL as they are.
    private function identifier(string $name): string
    {
        if (preg_match('/^[A-Za-z0-9_]+$/', $name) !== 1) {
            throw new RuntimeException("Unexpected database or user name: {$name}");
        }

        return $name;
    }
};
