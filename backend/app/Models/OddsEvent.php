<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\HasMany;

class OddsEvent extends Model
{
    protected $guarded = [];

    protected $casts = ['commence_time' => 'datetime', 'closing_marked_at' => 'datetime'];

    public function snapshots(): HasMany
    {
        return $this->hasMany(OddsSnapshot::class);
    }
}
