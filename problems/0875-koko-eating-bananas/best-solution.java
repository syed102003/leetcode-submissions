class Solution {
    public int calhours(int[] piles,int hourly){
        int th =0;
        for(int i=0;i<piles.length;i++){
            th+= Math.ceil((double) piles[i]/hourly);
        }
        return th;
    }
    public int minEatingSpeed(int[] piles, int h) {
        int low=1;
        int right= largest(piles);
        while(low<=right){
            int mid = low+(right-low)/2;
            int newh = calhours(piles,mid);
            if(newh<=h){
                right = mid-1;
            }else{
                low = mid+1;
            }

        }
        return low;
    }
    public int largest(int [] piles){
        int max = 0;
        for(int i=0;i<piles.length;i++){
            max = Math.max(max,piles[i]);
        }
        return max;
    }
}
