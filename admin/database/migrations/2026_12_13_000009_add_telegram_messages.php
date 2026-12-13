<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

/*
 * Commands come only from the admin panel: bot_commands.source goes.
 * telegram_messages: every notification the admin panel sends, with its delivery status (docs/contract.md).
 */
return new class extends Migration
{
    public function up(): void
    {
        Schema::table('bot_commands', function (Blueprint $table) {
            $table->dropColumn('source');
        });

        Schema::create('telegram_messages', function (Blueprint $table) {
            $table->id();
            $table->foreignId('event_id')->nullable()->constrained()->nullOnDelete();
            $table->string('kind', 32);
            $table->text('text');
            $table->string('driver', 8);
            $table->string('status', 16);
            $table->text('error')->nullable();
            $table->dateTime('created_at', 3);
            $table->dateTime('sent_at', 3)->nullable();

            $table->index(['status', 'id']);
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('telegram_messages');

        Schema::table('bot_commands', function (Blueprint $table) {
            $table->string('source', 16)->default('admin')->after('command');
        });
    }
};
