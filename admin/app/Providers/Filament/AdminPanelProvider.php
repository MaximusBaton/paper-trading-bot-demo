<?php

namespace App\Providers\Filament;

use Filament\Http\Middleware\Authenticate;
use Filament\Http\Middleware\AuthenticateSession;
use Filament\Http\Middleware\DisableBladeIconComponents;
use Filament\Http\Middleware\DispatchServingFilamentEvent;
use Filament\Panel;
use Filament\PanelProvider;
use Filament\View\PanelsRenderHook;
use Illuminate\Cookie\Middleware\AddQueuedCookiesToResponse;
use Illuminate\Cookie\Middleware\EncryptCookies;
use Illuminate\Foundation\Http\Middleware\PreventRequestForgery;
use Illuminate\Routing\Middleware\SubstituteBindings;
use Illuminate\Session\Middleware\StartSession;
use Illuminate\View\Middleware\ShareErrorsFromSession;

class AdminPanelProvider extends PanelProvider
{
    /**
     * Ink blue with a lilac accent (one dark theme, no switch). Green, red and amber carry a meaning only:
     * profit and running, loss and offline, warnings and paused.
     */
    public const COLORS = [
        'background' => '#121830',
        'card' => '#1B2342',
        'line' => '#323E66',
        'text' => '#E8EBF7',
        'muted' => '#9DA8CB',
        'accent' => '#A99BFF',
        'success' => '#4CC38A',
        'danger' => '#FF7676',
        'warning' => '#F2B84B',
    ];

    public function panel(Panel $panel): Panel
    {
        return $panel
            ->default()
            ->id('admin')
            ->path('admin')
            ->login()
            ->brandName('Paper Trading Bot')
            ->darkMode(isForced: true)
            ->colors([
                'primary' => self::COLORS['accent'],
                'success' => self::COLORS['success'],
                'danger' => self::COLORS['danger'],
                'warning' => self::COLORS['warning'],
                'info' => self::COLORS['accent'],
                // Filament's dark mode: 950 is the page, 900 the cards, 400 secondary text.
                'gray' => [
                    50 => '#F4F5FB',
                    100 => '#E8EBF7',
                    200 => '#D2D7EC',
                    300 => '#B8C0DD',
                    400 => '#9DA8CB',
                    500 => '#7480A8',
                    600 => '#4E5A85',
                    700 => '#323E66',
                    800 => '#252E52',
                    900 => '#1B2342',
                    950 => '#121830',
                ],
            ])
            ->renderHook(PanelsRenderHook::BODY_START, fn (): string => view('paper-trading-banner')->render())
            ->renderHook(PanelsRenderHook::HEAD_END, fn (): string => '<link rel="stylesheet" href="'.e(asset('css/paper-trading.css')).'">')
            ->discoverResources(in: app_path('Filament/Resources'), for: 'App\Filament\Resources')
            ->discoverPages(in: app_path('Filament/Pages'), for: 'App\Filament\Pages')
            ->discoverWidgets(in: app_path('Filament/Widgets'), for: 'App\Filament\Widgets')
            ->middleware([
                DisableBladeIconComponents::class,
                EncryptCookies::class,
                AddQueuedCookiesToResponse::class,
                StartSession::class,
                ShareErrorsFromSession::class,
                PreventRequestForgery::class,
                AuthenticateSession::class,
                SubstituteBindings::class,
                DispatchServingFilamentEvent::class,
            ])
            ->authMiddleware([
                Authenticate::class,
            ]);
    }
}
