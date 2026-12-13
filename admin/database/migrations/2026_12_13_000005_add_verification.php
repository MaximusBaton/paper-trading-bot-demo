<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

/*
 * What paper:verify needs to calculate everything again on its own:
 * - cycles.rules: the exchange's order rules the cycle was built with (size step, price digits, margin);
 * - equity_points.price: the price the equity was valued at;
 * - verification_runs: the result of every paper:verify run. Written by the admin panel only.
 * See docs/contract.md.
 */
return new class extends Migration
{
    public function up(): void
    {
        Schema::table('cycles', function (Blueprint $table) {
            $table->json('rules')->nullable()->after('params');
        });

        Schema::table('equity_points', function (Blueprint $table) {
            $table->decimal('price', 36, 18)->nullable()->after('at');
        });

        Schema::create('verification_runs', function (Blueprint $table) {
            $table->id();
            $table->string('account', 16);
            $table->dateTime('started_at', 3);
            $table->dateTime('finished_at', 3);
            $table->unsignedInteger('cycles_checked');
            $table->unsignedInteger('fills_checked');
            $table->unsignedInteger('funding_checked');
            $table->unsignedInteger('equity_points_checked');
            $table->unsignedInteger('problem_count');
            $table->json('problems');

            $table->foreign('account')->references('code')->on('accounts');
            $table->index(['account', 'id']);
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('verification_runs');

        Schema::table('equity_points', function (Blueprint $table) {
            $table->dropColumn('price');
        });

        Schema::table('cycles', function (Blueprint $table) {
            $table->dropColumn('rules');
        });
    }
};
