<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;

class OddsSnapshot extends Model
{
    public $timestamps = false;

    protected $guarded = [];

    protected $casts = [
        'captured_at' => 'datetime',
        'bookmaker_updated_at' => 'datetime',
        'is_closing' => 'boolean',
        'line' => 'float',
        'price' => 'float',
    ];
}
